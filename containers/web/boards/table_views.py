from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.text import slugify
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from boards import tables
from boards.copying import get_copy_name, get_table_columns
from boards.forms import TableColumnForm, TableForm, TableImportForm, TableRowForm
from boards.models import Table, TableColumn, TableRow
from boards.table_display import get_visible_columns, is_hidden_by_filter
from boards.table_files import export_rows, import_rows, read_file
from boards.views import get_card, run
from core.actor import Actor
from core.exceptions import ConflictError
from core.forms import add_validation_errors


@require_POST
@login_required
def table_create(request, card_uuid):
    """Starts with the columns of a template. The next page changes them."""
    card = get_card(request, card_uuid)
    if run(request, tables.create_table, card, get_table_columns(request.POST.get('template', ''))):
        return redirect('table_manage', card.table.uuid)
    return redirect('card_detail', card.uuid)


@login_required
def table_manage(request, table_uuid):
    table = Table.objects.get_editable_or_404(request.user, uuid=table_uuid)
    form = TableForm(request.POST or None, instance=table)
    if form.is_valid():
        # The form already changed the object, and the service compares it with the saved values.
        saved = Table.objects.get_accessible_or_404(request.user, uuid=table.uuid)
        if run(request, tables.update_table, saved, dict(form.cleaned_data), success=_('Table saved.')):
            return redirect('card_detail', table.card.uuid)
    return render(request, 'boards/table_manage.html', {
        'table': table, 'columns': table.columns.all(), 'form': form, 'page_title': _('Table columns'),
        'back_url': reverse('card_detail', args=[table.card.uuid]),
    })


@login_required
def table_delete(request, table_uuid):
    table = Table.objects.get_editable_or_404(request.user, uuid=table_uuid)
    card = table.card
    if request.method == 'POST':
        run(request, tables.delete_table, table, success=_('Table deleted.'))
        return redirect('card_detail', card.uuid)
    columns, rows = table.columns.count(), table.rows.count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Table'), 'object_name': card.title, 'cancel_url': reverse('table_manage', args=[table.uuid]),
        'consequences': [
            ngettext('%(count)d column will be deleted.', '%(count)d columns will be deleted.', columns) % {
                'count': columns},
            ngettext('%(count)d row will be deleted.', '%(count)d rows will be deleted.', rows) % {'count': rows},
        ],
    })


@login_required
def table_column_manage(request, table_uuid, column_uuid=None):
    table = Table.objects.get_editable_or_404(request.user, uuid=table_uuid)
    column = (
        TableColumn.objects.get_editable_or_404(request.user, uuid=column_uuid, table=table) if column_uuid else None)
    form = TableColumnForm(
        request.POST or None, instance=column, can_hide=column is None or column != table.title_column)
    if form.is_valid():
        actor = Actor.from_request(request)
        try:
            if column:
                saved = TableColumn.objects.get_accessible_or_404(request.user, uuid=column.uuid)
                tables.update_column(actor, saved, form.cleaned_data)
            else:
                tables.create_column(actor, table, form.cleaned_data)
        except ValidationError as error:
            add_validation_errors(form, error)
        else:
            messages.success(request, _('Column saved.'))
            return redirect('table_manage', table.uuid)
    return render(request, 'boards/table_column_form.html', {
        'form': form, 'page_title': _('Edit column') if column else _('Add column'),
        'cancel_url': reverse('table_manage', args=[table.uuid]),
        'delete_url': reverse('table_column_delete', args=[column.uuid]) if column else '', 'column': column,
    })


@require_POST
@login_required
def table_column_duplicate(request, column_uuid):
    column = TableColumn.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    run(request, tables.duplicate_column, column, get_copy_name(column.name, 100), success=_('Column duplicated.'))
    return redirect('table_manage', column.table.uuid)


@login_required
def table_import(request, table_uuid):
    table = Table.objects.get_editable_or_404(request.user, uuid=table_uuid)
    visible = get_visible_columns(table)
    form = TableImportForm(
        request.POST or None, request.FILES or None, column_names=[column.name for column in visible],
        has_hidden=len(visible) < table.columns.count())
    if form.is_valid():
        values = form.cleaned_data
        try:
            file = values.pop('file')
            text = values.pop('text')
            total = import_rows(Actor.from_request(request), table, read_file(file) if file else text, **values)
        except ValidationError as error:
            for message in error.messages:
                form.add_error(None, message)
        else:
            messages.success(request, ngettext(
                '%(count)d row added.', '%(count)d rows added.', total) % {'count': total})
            return redirect('card_detail', table.card.uuid)
    return render(request, 'generic_form.html', {
        'form': form, 'page_title': _('Import rows'), 'submit_label': _('Import'),
        'cancel_url': reverse('card_detail', args=[table.card.uuid]),
    })


@login_required
def table_export(request, table_uuid):
    table = Table.objects.get_accessible_or_404(request.user, uuid=table_uuid)
    response = HttpResponse(export_rows(table), content_type='text/csv; charset=utf-8')
    name = slugify(table.card.title)[:80] or 'table'
    response['Content-Disposition'] = f'attachment; filename="{name}.csv"'
    return response


@require_POST
@login_required
def table_column_move(request, column_uuid):
    column = TableColumn.objects.get_accessible_or_404(request.user, uuid=column_uuid)
    position = request.POST.get('position', '')
    if not position.isdecimal():
        raise Http404
    run(request, tables.move_column, column, int(position))
    return redirect('table_manage', column.table.uuid)


@login_required
def table_column_delete(request, column_uuid):
    column = TableColumn.objects.get_editable_or_404(request.user, uuid=column_uuid)
    table = column.table
    if request.method == 'POST':
        run(request, tables.delete_column, column, success=_('Column deleted.'))
        return redirect('table_manage', table.uuid)
    values = table.rows.filter(values__has_key=column.key).count()
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Column'), 'object_name': column.name,
        'cancel_url': reverse('table_manage', args=[table.uuid]),
        'consequences': [ngettext(
            '%(count)d value will be deleted.', '%(count)d values will be deleted.', values,
        ) % {'count': values}] if values else [],
    })


@login_required
def table_row_manage(request, table_uuid, row_uuid=None):
    table = Table.objects.get_editable_or_404(request.user, uuid=table_uuid)
    row = TableRow.objects.get_editable_or_404(request.user, uuid=row_uuid, table=table) if row_uuid else None
    form = TableRowForm(request.POST or None, columns=tables.get_columns(table), row=row)
    conflict = None
    if form.is_valid():
        actor = Actor.from_request(request)
        try:
            if row:
                saved = tables.update_row(actor, row, form.get_values(), form.cleaned_data['version'])
            else:
                saved = tables.create_rows(actor, table, [form.get_values()])[0]
        except ConflictError as error:
            conflict = error
            # Saving again after the warning replaces the newer version.
            form.data = form.data.copy()
            form.data['version'] = error.current.version
        except ValidationError as error:
            form.add_service_errors(error)
        else:
            if is_hidden_by_filter(request, table, saved):
                messages.success(
                    request, _('Row saved. The current filter hides it.'),
                    extra_tags=f'{_("View row")}|{reverse("card_detail", args=[table.card.uuid])}?row={saved.uuid}')
            else:
                messages.success(request, _('Row saved.'))
            if 'add_another' in request.POST:
                return redirect('table_row_create', table.uuid)
            return redirect('card_detail', table.card.uuid)
    return render(request, 'boards/table_row_form.html', {
        'form': form, 'row': row, 'conflict': conflict, 'page_title': _('Edit row') if row else _('Add row'),
        'cancel_url': reverse('card_detail', args=[table.card.uuid]),
    }, status=409 if conflict else 200)


@login_required
def table_row_delete(request, row_uuid):
    row = TableRow.objects.get_editable_or_404(request.user, uuid=row_uuid)
    table = row.table
    if request.method == 'POST':
        run(request, tables.delete_row, row, success=_('Row deleted.'))
        return redirect('card_detail', table.card.uuid)
    return render(request, 'generic_delete_confirmation.html', {
        'object_type': _('Row'), 'object_name': row,
        'cancel_url': reverse('table_row_manage', args=[table.uuid, row.uuid]),
    })
