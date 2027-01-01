"""Files of the cards. They are in a folder of the server, outside the public files, and only the views send them."""

import logging
import mimetypes
import unicodedata
from functools import partial
from uuid import uuid4

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum
from django.template.defaultfilters import filesizeformat
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from PIL import Image, ImageOps

from activity.services import describe_fields, record
from boards.models import Attachment
from boards.services import begin, require_active, save_new
from core.permissions import CARDS_MANAGE
from tenancy.models import Tenant

logger = logging.getLogger(__name__)

IMAGE_FORMATS = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'GIF': 'image/gif', 'WEBP': 'image/webp'}
MAX_IMAGE_PIXELS = 50_000_000
THUMBNAIL_SIZE = (480, 480)
MAX_NAME_LENGTH = 250


def clean_name(name):
    """The last part of the path, without control characters, keeping the extension if it has to be shortened."""
    name = str(name).replace('\\', '/').rpartition('/')[2]
    name = ''.join(character for character in name if unicodedata.category(character)[0] != 'C').strip()
    stem, dot, extension = name.rpartition('.')
    if len(name) > MAX_NAME_LENGTH and stem and len(extension) <= 20:
        return stem[:MAX_NAME_LENGTH - len(extension) - 1] + dot + extension
    return name[:MAX_NAME_LENGTH]


def get_used_space(tenant):
    return Attachment.objects.filter(tenant=tenant).aggregate(total=Sum('size'))['total'] or 0


def check_space(tenant, size):
    """Locks the account, so files sent at the same time do not exceed its space."""
    Tenant.objects.select_for_update().get(uuid=tenant.uuid)
    if settings.ATTACHMENTS_ACCOUNT_BYTES and get_used_space(tenant) + size > settings.ATTACHMENTS_ACCOUNT_BYTES:
        raise ValidationError(_('There is not enough attachment space in the account of this board.'))


def get_too_large_message():
    return _('The file exceeds the limit of %(size)s.') % {'size': filesizeformat(settings.ATTACHMENT_MAX_BYTES)}


def create_thumbnail(file, path):
    """Returns the type of a supported image, after saving a small version of it. Any other file returns nothing."""
    try:
        with Image.open(file, formats=list(IMAGE_FORMATS)) as image:
            content_type = IMAGE_FORMATS[image.format]
            if image.width * image.height > MAX_IMAGE_PIXELS:
                return ''
            image.draft('RGB', THUMBNAIL_SIZE)
            small = ImageOps.exif_transpose(image)
            small.thumbnail(THUMBNAIL_SIZE)
            small.convert('RGBA' if 'A' in small.getbands() or 'transparency' in image.info else 'RGB').save(
                path, 'WEBP', quality=80)
            return content_type
    except Exception as error:
        # Damaged images raise errors of many types. The file is kept as a regular attachment.
        logger.info('No thumbnail for an attachment: %s', type(error).__name__)
        path.unlink(missing_ok=True)
        return ''
    finally:
        file.seek(0)


@transaction.atomic
def create_attachment(actor, card, file, name=''):
    begin(actor, CARDS_MANAGE, card)
    require_active(card)
    if file.size > settings.ATTACHMENT_MAX_BYTES:
        raise ValidationError(get_too_large_message())
    if not file.size:
        raise ValidationError(_('The file is empty.'))
    check_space(card.tenant, file.size)
    uuid = uuid4()
    attachment = Attachment(
        uuid=uuid, tenant=card.tenant, card=card, author=actor.user, author_name=actor.name,
        name=clean_name(name or file.name), size=file.size,
        path=f'{card.tenant.uuid}/{timezone.now():%Y/%m}/{uuid}',
    )
    attachment.file_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with attachment.file_path.open('wb') as saved:
            for chunk in file.chunks():
                saved.write(chunk)
        file.seek(0)
        attachment.content_type = create_thumbnail(file, attachment.thumbnail_path)
        attachment.has_thumbnail = bool(attachment.content_type)
        if not attachment.content_type:
            attachment.content_type = mimetypes.guess_type(attachment.name)[0] or 'application/octet-stream'
        return save_new(actor, attachment, CARDS_MANAGE, ['name'])
    except BaseException:
        remove_files([attachment.file_path, attachment.thumbnail_path])
        raise


def move_to_account(attachments, tenant):
    """Moves files to the folder of another account. The previous ones are removed after the changes are saved."""
    previous, created = [], []
    try:
        for attachment in attachments:
            paths = [attachment.file_path, attachment.thumbnail_path]
            attachment.path = f'{tenant.uuid}/{attachment.path.partition("/")[2]}'
            for source, target in zip(paths, [attachment.file_path, attachment.thumbnail_path]):
                if not source.exists():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.hardlink_to(source)
                created.append(target)
                previous.append(source)
            Attachment.objects.filter(uuid=attachment.uuid).update(path=attachment.path)
    except BaseException:
        remove_files(created)
        raise
    transaction.on_commit(partial(remove_files, previous))
    return created


@transaction.atomic
def delete_attachment(actor, attachment):
    begin(actor, CARDS_MANAGE, attachment)
    require_active(attachment.card)
    record(actor, 'deleted', attachment, CARDS_MANAGE, describe_fields(attachment, ['name'], 'before'))
    attachment.delete()


def remove_files(paths):
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception('An attachment could not be removed from the disk.')


def remove_files_of(sender, instance, **kwargs):
    """Also runs when the card, the board or the account is deleted."""
    transaction.on_commit(partial(remove_files, [instance.file_path, instance.thumbnail_path]))
