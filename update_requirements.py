"""
Regenerates the pinned requirements.txt from requirements.in and checks that nothing breaks.

The new file only replaces the current one when every required step passes. The checks run in a separate compose
project, which is removed at the end. Logs are kept in .tmp/update_requirements/logs.

The upgrade step applies the migrations to a copy of the development database, or to the file given with --upgrade-db,
in the custom format of pg_dump. The original database is never changed.

Usage: ./update_requirements.sh [--upgrade-db FILE] [--skip-upgrade-db] [--skip-audit]
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / 'containers' / 'web'
REQUIREMENTS = WEB_DIR / 'requirements.txt'
WORK_DIR = BASE_DIR / '.tmp' / 'update_requirements'
LOG_DIR = WORK_DIR / 'logs'
NEW_REQUIREMENTS = WORK_DIR / 'requirements.txt'
PREVIOUS_REQUIREMENTS = WORK_DIR / 'requirements.txt.previous'
PYTHON_IMAGE = 'python:3.14-slim'
WHEEL_PLATFORMS = {
    'amd64': ['manylinux_2_28_x86_64', 'manylinux_2_17_x86_64', 'manylinux2014_x86_64'],
    'arm64': ['manylinux_2_28_aarch64', 'manylinux_2_17_aarch64', 'manylinux2014_aarch64'],
}
PROJECT = 'boardtiller-requirements-check'
IMAGE = f'{PROJECT}:latest'
DATABASE = 'boardtiller'
UPGRADE_DATABASE = 'boardtiller_upgrade'
STARTUP_TIMEOUT_SECONDS = 120
PAGES = ['/sign-in/', '/manifest.webmanifest', '/api/v1/guide.md']
# Only for the temporary containers. Without EMAIL_HOST, they never send emails.
STACK_ENVIRONMENT = {
    'SECRET_KEY': 'requirements-check', 'POSTGRES_PASSWORD': 'requirements-check', 'SITE_HOST': 'localhost',
    'EMAIL_HOST': '', 'DEFAULT_FROM_EMAIL': '', 'EMAIL_2FA_ENABLED': 'false', 'UNSPLASH_ACCESS_KEY': '',
}
STACK_OVERRIDE = f"""services:
  web:
    image: {IMAGE}
    ports: !reset []
    restart: 'no'
  worker:
    image: {IMAGE}
    restart: 'no'
  db:
    restart: 'no'
"""
PAGE_SCRIPT = (
    'import sys, urllib.request\n'
    'request = urllib.request.Request("http://127.0.0.1:8000" + sys.argv[1], headers={"Host": "localhost"})\n'
    'print(urllib.request.urlopen(request, timeout=10).status)\n'
)
COUNT_QUERY = (
    "SELECT tablename, (xpath('/row/total/text()', query_to_xml(format('SELECT count(*) AS total FROM %I', tablename), "
    "false, true, '')))[1] FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
)
# Runs inside the image. Each suite is a process, because "test --parallel" stops responding with Django 5.2 on
# Python 3.14.
TEST_SCRIPT = '''
import os, subprocess, sys
from pathlib import Path

if len(sys.argv) > 1:
    from django.conf import settings
    from django.core.management import execute_from_command_line
    if settings.DATABASE_ENGINE == 'postgresql':
        settings.DATABASES['default']['TEST'] = {'NAME': f'test_{sys.argv[1]}'}
    execute_from_command_line(['manage.py', 'test', sys.argv[1], '--noinput'])
    sys.exit()

coverage = [sys.executable, '-m', 'coverage']
omit = '--omit=*/migrations/*,*/test*.py,manage.py'
processes = {}
for suite in sorted({path.parent.name for path in Path('/app').glob('*/test*.py')}):
    output = open(f'/tmp/{suite}.log', 'w')
    processes[suite] = subprocess.Popen(
        [*coverage, 'run', '--parallel-mode', '--source=/app', omit, __file__, suite],
        stdout=output, stderr=subprocess.STDOUT)
failed = [suite for suite, process in processes.items() if process.wait()]
for suite in processes:
    print(f'=== {suite}')
    print(Path(f'/tmp/{suite}.log').read_text())
subprocess.run([*coverage, 'combine', '--quiet'], check=True)
subprocess.run([*coverage, 'html', '--quiet', '--directory', '/check/coverage'], check=True)
subprocess.run([*coverage, 'report', '--format=total'], check=True, stdout=open('/check/coverage.txt', 'w'))
subprocess.run(['chown', '-R', os.environ['OUTPUT_OWNER'], '/check'], check=True)
if failed:
    sys.exit('Failed: ' + ', '.join(failed))
'''


class StepFailed(Exception):
    pass


class Report:
    def __init__(self):
        self.results = []

    def add(self, step, status, detail=''):
        self.results.append((step, status, detail))
        print(f'  {status:<8} {detail}', flush=True)

    @property
    def failed(self):
        return any(status == 'FAILED' for _step, status, _detail in self.results)

    def show(self):
        """Only the first line of each detail, because the others were already displayed."""
        print('\nSummary')
        for step, status, detail in self.results:
            print(f'  {step:<14} {status:<8} {detail.partition(chr(10))[0]}')


def run(arguments, log_name, check=True, stdin=None, stdout=None):
    """Everything goes to the log. The output is returned, unless it goes to a file."""
    log_path = LOG_DIR / f'{log_name}.log'
    arguments = [str(argument) for argument in arguments]
    result = subprocess.run(
        arguments, cwd=BASE_DIR, env={**os.environ, **STACK_ENVIRONMENT}, stdin=stdin or subprocess.DEVNULL,
        stdout=stdout or subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    output = result.stdout or ''
    with open(log_path, 'a') as log_file:
        log_file.write(f'$ {" ".join(arguments)}\n{output}\n{result.stderr}\n')
    if check and result.returncode != 0:
        tail = '\n'.join((output + result.stderr).strip().splitlines()[-15:])
        raise StepFailed(f'see {log_path}\n{tail}')
    return result


def run_python(command, log_name, **options):
    """A command in the official Python image, the same one the Dockerfile uses."""
    return run(['docker', 'run', '--rm', '-e', 'PIP_ROOT_USER_ACTION=ignore', '-e', 'PIP_DISABLE_PIP_VERSION_CHECK=1',
                '-v', f'{WEB_DIR}:/source:ro', '-v', f'{WORK_DIR}:/work:ro', PYTHON_IMAGE, 'sh', '-c', command],
               log_name, **options)


def compose(arguments, log_name='stack', **options):
    command = ['docker', 'compose', '-p', PROJECT, '--env-file', WORK_DIR / 'stack.env',
               '-f', 'docker-compose-postgresql.yml', '-f', WORK_DIR / 'override.yml']
    return run([*command, *arguments], log_name, **options)


def resolve():
    result = run_python(
        'pip install --quiet -r /source/requirements.in >&2 && pip check >&2 && pip freeze --exclude pip', 'resolve')
    NEW_REQUIREMENTS.write_text(result.stdout)
    return f'{len(read_requirements(NEW_REQUIREMENTS))} packages'


def read_requirements(path):
    requirements = {}
    for line in path.read_text().splitlines():
        if '==' in line:
            name, version = line.strip().split('==', 1)
            requirements[re.sub(r'\[.*\]', '', name).lower().replace('_', '-')] = version
    return requirements


def show_changes():
    current, new = read_requirements(REQUIREMENTS), read_requirements(NEW_REQUIREMENTS)
    print('\n[changes]')
    for name in sorted(set(current) | set(new)):
        before, after = current.get(name), new.get(name)
        if before is None:
            print(f'    + {name} {after} (added)')
        elif after is None:
            print(f'    - {name} {before} (removed)')
        elif before != after:
            marker = '  <- major version' if before.split('.')[0] != after.split('.')[0] else ''
            print(f'    {name}: {before} -> {after}{marker}')
    if current == new:
        print('    none')


def check_wheels():
    for architecture, platforms in WHEEL_PLATFORMS.items():
        options = ' '.join(f'--platform {platform}' for platform in platforms)
        run_python(f'pip download --quiet --no-deps --only-binary :all: {options} --python-version 3.14 '
                   '--implementation cp --dest /tmp/wheels -r /work/requirements.txt', 'wheels')
    return ', '.join(WHEEL_PLATFORMS)


def audit():
    result = run_python('pip install --quiet pip-audit >&2 && pip-audit --disable-pip --no-deps --progress-spinner off '
                        '-r /work/requirements.txt', 'audit', check=False)
    if result.returncode != 0:
        raise StepFailed(f'see {LOG_DIR / "audit.log"}\n{result.stdout.strip() or "the audit was not completed"}')
    return 'no known vulnerabilities'


def build():
    run(['docker', 'build', '-t', IMAGE, WEB_DIR], 'build')
    run(['docker', 'run', '--rm', '--entrypoint', 'pip', IMAGE, 'check'], 'build')
    return 'image built, pip check passed'


def run_in_image(arguments, log_name, options=(), **settings):
    return compose(['run', '--rm', '--no-deps', *options, '--entrypoint', 'python', 'web', *arguments], log_name,
                   **settings)


def start_database():
    compose(['up', '-d', 'db'])
    run_in_image(['manage.py', 'wait_for_database'], 'stack')


def run_suites(engine):
    output_dir = WORK_DIR / 'tests' / engine
    output_dir.mkdir(parents=True)
    (output_dir / 'run.py').write_text(TEST_SCRIPT)
    # Coverage is installed only in this container, which is removed at the end.
    command = ('pip install --quiet --root-user-action ignore --disable-pip-version-check coverage '
               '&& exec python /check/run.py')
    environment = {
        'DJANGO_SETTINGS_MODULE': 'boardtiller.settings', 'PYTHONPATH': '/app', 'COVERAGE_FILE': '/tmp/coverage.data',
        'DATABASE_ENGINE': engine, 'SQLITE_PATH': '/tmp/boardtiller.sqlite3',
        'PYTHONWARNINGS': 'always::DeprecationWarning', 'OUTPUT_OWNER': f'{os.getuid()}:{os.getgid()}'}
    variables = [argument for name, value in environment.items() for argument in ('-e', f'{name}={value}')]
    result = compose(['run', '--rm', '--no-deps', '--user', 'root', '-v', f'{output_dir}:/check', *variables,
                      '--entrypoint', 'sh', 'web', '-c', command], 'tests', check=False)
    total = sum(int(number) for number in re.findall(r'^Ran (\d+) tests?', result.stdout, re.MULTILINE))
    if result.returncode != 0 or not total:
        failures = re.findall(r'^(?:FAIL|ERROR): .+$', result.stdout, re.MULTILINE)
        detail = '\n'.join(failures or (result.stdout + result.stderr).strip().splitlines()[-15:])
        raise StepFailed(f'{total} tests, see {LOG_DIR / "tests.log"}\n{detail}')
    return output_dir, result, total


def run_tests(report):
    run_in_image(['manage.py', 'check'], 'tests')
    run_in_image(['manage.py', 'makemigrations', '--check', '--dry-run'], 'tests')
    report.add('sqlite', 'ok', f'{run_suites("sqlite")[2]} tests')
    output_dir, result, total = run_suites('postgresql')
    coverage = (output_dir / 'coverage.txt').read_text().strip()
    report.add('tests', 'ok', f'{total} tests, {coverage}% of the code, see {output_dir / "coverage/index.html"}')
    warnings = set(re.findall(
        r'^\S+:\d+: (\w*(?:DeprecationWarning|RemovedInDjango\d+Warning): .+)$', result.stdout, re.MULTILINE))
    for warning in sorted(warnings):
        print(f'    {warning}')
    report.add('deprecations', 'warning' if warnings else 'ok', f'{len(warnings)} different warnings')


def database_command(arguments, **options):
    return compose(['exec', '-T', 'db', *arguments], 'upgrade', **options)


def count_rows():
    result = database_command(['psql', '-U', DATABASE, '-d', UPGRADE_DATABASE, '-At', '-F', ' ', '-c', COUNT_QUERY])
    return {name: int(total) for name, total in (line.split() for line in result.stdout.splitlines() if line)}


def copy_development_database(path):
    with open(path, 'wb') as dump:
        run(['docker', 'compose', '-f', 'docker-compose-dev.yml', 'exec', '-T', 'db', 'pg_dump', '-Fc', '-U', DATABASE,
             DATABASE], 'upgrade', stdout=dump)


def test_upgrade(dump_path, report):
    """The copy has personal data, so it is always deleted at the end."""
    copy = WORK_DIR / 'development.dump'
    try:
        if dump_path is None:
            copy_development_database(copy)
        database_command(['createdb', '-U', DATABASE, UPGRADE_DATABASE])
        with open(dump_path or copy, 'rb') as dump:
            database_command(['pg_restore', '-U', DATABASE, '--no-owner', '--exit-on-error', '-d', UPGRADE_DATABASE],
                             stdin=dump)
    finally:
        copy.unlink(missing_ok=True)
    before = count_rows()
    database = ('-e', f'POSTGRES_DB={UPGRADE_DATABASE}')
    plan = run_in_image(['manage.py', 'showmigrations', '--plan'], 'upgrade', database)
    run_in_image(['manage.py', 'migrate', '--noinput'], 'upgrade', database)
    after = count_rows()
    losses = [f'{name}: {total} -> {after.get(name, "table removed")}' for name, total in before.items()
              if after.get(name, -1) < total]
    for loss in losses:
        print(f'    {loss}')
    detail = f'{plan.stdout.count("[ ]")} migrations applied to {sum(before.values())} rows'
    report.add('upgrade', 'warning' if losses else 'ok',
               f'{detail}, {len(losses)} tables lost rows' if losses else detail)


def get_running_services():
    return set(compose(['ps', '--status', 'running', '--services']).stdout.split())


def test_startup(report):
    compose(['up', '-d'])
    try:
        deadline = time.monotonic() + STARTUP_TIMEOUT_SECONDS
        pages = list(PAGES)
        while pages:
            result = compose(['exec', '-T', 'web', 'python', '-c', PAGE_SCRIPT, pages[0]], check=False)
            if result.returncode == 0 and result.stdout.strip() == '200':
                pages.pop(0)
            elif time.monotonic() > deadline or 'web' not in get_running_services():
                raise StepFailed(f'{pages[0]} did not answer, see {LOG_DIR / "containers.log"}')
            else:
                time.sleep(3)
        # Time for the worker to run its tasks once.
        time.sleep(10)
        stopped = {'web', 'worker', 'db'} - get_running_services()
        if stopped:
            raise StepFailed(f'stopped: {", ".join(sorted(stopped))}, see {LOG_DIR / "containers.log"}')
    finally:
        compose(['logs', '--no-color', 'web', 'worker'], 'containers', check=False)
    errors = (LOG_DIR / 'containers.log').read_text().count('Traceback (most recent call last)')
    detail = f'{len(PAGES)} pages answered, 3 containers running'
    report.add('startup', 'warning' if errors else 'ok',
               f'{detail}, {errors} errors in {LOG_DIR / "containers.log"}' if errors else detail)


def run_step(report, name, action, is_required=True):
    """An action returns the detail of its result, or adds its own results to the report."""
    print(f'\n[{name}]', flush=True)
    try:
        detail = action()
    except StepFailed as error:
        report.add(name, 'FAILED' if is_required else 'warning', str(error))
    else:
        if detail:
            report.add(name, 'ok', detail)
    return not report.failed


def check_image(report, dump_path, skips_upgrade):
    if not run_step(report, 'build', build):
        return
    compose(['down', '-v', '--remove-orphans'], check=False)
    try:
        if not run_step(report, 'database', lambda: start_database() or 'ready'):
            return
        run_step(report, 'tests', lambda: run_tests(report))
        if skips_upgrade:
            report.add('upgrade', 'skipped')
        else:
            run_step(report, 'upgrade', lambda: test_upgrade(dump_path, report))
        run_step(report, 'startup', lambda: test_startup(report))
    finally:
        compose(['down', '-v', '--remove-orphans'], check=False)
        run(['docker', 'image', 'rm', IMAGE], 'build', check=False)


def main():
    parser = argparse.ArgumentParser(description='Update the Python packages and check that nothing breaks.')
    parser.add_argument('--upgrade-db', type=Path, metavar='FILE',
                        help='file of pg_dump -Fc used by the upgrade step (default: the development database)')
    parser.add_argument('--skip-upgrade-db', action='store_true',
                        help='do not test the migrations on a copy of the data')
    parser.add_argument('--skip-audit', action='store_true', help='do not check for known vulnerabilities')
    options = parser.parse_args()
    dump_path = options.upgrade_db and options.upgrade_db.resolve()
    if dump_path and not dump_path.is_file():
        parser.error(f'{dump_path} was not found.')

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    LOG_DIR.mkdir(parents=True)
    (WORK_DIR / 'stack.env').write_text(''.join(f'{name}={value}\n' for name, value in STACK_ENVIRONMENT.items()))
    (WORK_DIR / 'override.yml').write_text(STACK_OVERRIDE)
    report = Report()
    started = time.monotonic()

    if run_step(report, 'resolve', resolve):
        show_changes()
        run_step(report, 'wheels', check_wheels)
        if options.skip_audit:
            report.add('audit', 'skipped')
        else:
            run_step(report, 'audit', audit, is_required=False)
    if not report.failed:
        # The build needs the new file in place. The previous one returns unless every check passes.
        shutil.copyfile(REQUIREMENTS, PREVIOUS_REQUIREMENTS)
        shutil.copyfile(NEW_REQUIREMENTS, REQUIREMENTS)
        is_approved = False
        try:
            check_image(report, dump_path, options.skip_upgrade_db)
            is_approved = not report.failed
        finally:
            if not is_approved:
                shutil.copyfile(PREVIOUS_REQUIREMENTS, REQUIREMENTS)

    report.show()
    minutes, seconds = divmod(int(time.monotonic() - started), 60)
    result = 'was not changed' if report.failed else 'was updated'
    print(f'\nrequirements.txt {result} ({minutes}m{seconds:02d}s)')
    sys.exit(1 if report.failed else 0)


if __name__ == '__main__':
    main()
