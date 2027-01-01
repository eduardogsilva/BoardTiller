from django.core.exceptions import PermissionDenied, ValidationError
from django.urls import reverse
from django.utils import translation

from activity.models import ActivityEntry
from activity.sentences import describe
from boards import services, tables
from boards.cell_matching import parse_local_number
from boards.forms import TableRowForm
from boards.models import TableColumn, TableRow
from boards.table_display import sort_rows
from core.actor import Actor
from core.exceptions import ConflictError
from core.testing import BoardTestCase


class TableTestCase(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.table = tables.create_table(self.actor, self.card, [
            {'name': 'Expense'}, {'name': 'Ana', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'},
            {'name': 'Bruno', 'type': 'number', 'decimal_places': 2, 'summary': 'average'},
            {'name': 'Date', 'type': 'date', 'summary': 'latest'},
            {'name': 'Kind', 'type': 'option', 'options': ['Food', 'Hotel'], 'summary': 'count'},
            {'name': 'Paid', 'type': 'checkbox', 'summary': 'count'}, {'name': 'Receipt', 'type': 'link'},
        ], show_row_summary=True)
        self.columns = {column.name: column for column in self.table.columns.all()}

    def add(self, **values):
        return tables.create_rows(self.actor, self.table, [values])[0]

    def get_totals(self):
        self.table.refresh_from_db()
        return self.table.totals


class TableValueTests(TableTestCase):
    def test_invalid_values_identify_the_column(self):
        for name, value in [
            ('Ana', 'ten'), ('Ana', '1.005'), ('Ana', '1e400'), ('Ana', 'NaN'), ('Ana', True), ('Ana', 10 ** 15),
            ('Date', '31/12/2026'), ('Date', 5), ('Kind', 'Car'), ('Paid', 'yes'), ('Receipt', 'javascript:alert(1)'),
            ('Receipt', 'ftp://example.com'), ('Expense', 7), ('Expense', 'x' * 1001), ('Missing', 'x'),
        ]:
            with self.subTest(name=name, value=value), self.assertRaises(ValidationError) as caught:
                self.add(**{name: value})
            self.assertEqual(list(caught.exception.message_dict), [name])
        self.assertFalse(self.table.rows.exists())

    def test_one_invalid_row_adds_none(self):
        with self.assertRaises(ValidationError) as caught:
            tables.create_rows(self.actor, self.table, [{'Expense': 'Hotel'}, {'Ana': 'x'}, {}])
        self.assertEqual(list(caught.exception.message_dict), ['rows[1].Ana', 'rows[2]'])
        self.assertFalse(self.table.rows.exists())

    def test_summaries_are_exact_and_ignore_empty_cells(self):
        self.add(Expense='Hotel', Ana=0.1, Bruno='10', Date='2027-01-05', Kind='hotel', Paid=True)
        self.add(Expense='Food', Ana='0.2', Date='2027-01-02', Kind='Food')
        self.add(Expense='Gas', Bruno='5.01', Paid=False)
        totals = self.get_totals()
        summaries = {column.name: totals['columns'].get(column.key) for column in self.columns.values()}
        self.assertEqual(totals['rows'], 3)
        self.assertEqual(summaries['Ana'], {'type': 'sum', 'value': '0.30'})
        self.assertEqual(summaries['Bruno'], {'type': 'average', 'value': '7.51'})
        self.assertEqual(summaries['Date'], {'type': 'latest', 'value': '2027-01-05'})
        self.assertEqual(summaries['Kind'], {'type': 'count', 'options': {'Food': 1, 'Hotel': 1}})
        self.assertEqual(summaries['Paid'], {'type': 'count', 'selected': 1, 'total': 3})
        self.assertIsNone(summaries['Expense'])
        self.assertEqual(totals['grand_total'], {'sum': '15.31', 'selected': 1, 'total': 3})

    def test_title_and_excluded_columns_are_not_summarized(self):
        self.add(Expense='Hotel', Ana=1, Bruno=2)
        tables.update_column(self.actor, self.columns['Bruno'], {'in_row_summary': False})
        self.assertEqual(self.get_totals()['grand_total']['sum'], '1.00')
        tables.update_table(self.actor, self.table, {'title_column': self.columns['Ana']})
        totals = self.get_totals()
        self.assertNotIn(self.columns['Ana'].key, totals['columns'])
        self.assertNotIn('sum', totals['grand_total'])

    def test_limits_of_rows_and_columns(self):
        TableRow.objects.bulk_create([
            TableRow(tenant=self.table.tenant, table=self.table, values={self.columns['Expense'].key: 'x'})
            for position in range(tables.MAX_ROWS - 1)])
        self.add(Expense='Last one')
        with self.assertRaises(ValidationError):
            self.add(Expense='One more')
        for position in range(tables.MAX_COLUMNS - len(self.columns)):
            tables.create_column(self.actor, self.table, {'name': f'Column {position}'})
        with self.assertRaises(ValidationError):
            tables.create_column(self.actor, self.table, {'name': 'One more'})

    def test_numbers_are_accepted_in_the_format_of_the_reader(self):
        for language, typed, expected in [
            ('en', '1,234.56', '1234.56'), ('en', '1,234', '1234'), ('en', '12.5', '12.5'),
            ('pt-br', '1.234,56', '1234.56'), ('pt-br', '1.234', '1234'), ('pt-br', '12,5', '12.5'),
            ('pt-br', '12.5', '12.5'), ('pt-br', '-1.234.567', '-1234567'),
        ]:
            with self.subTest(language=language, typed=typed), translation.override(language):
                self.assertEqual(parse_local_number(typed), expected)

    def test_empty_cells_stay_at_the_end_when_sorting(self):
        for values in ({'Expense': 'b', 'Ana': 10}, {'Expense': 'C'}, {'Expense': 'a', 'Ana': 9}):
            self.add(**values)
        rows, columns = list(self.table.rows.all()), list(self.columns.values())
        for sort, expected in [
            (self.columns['Ana'].key, ['a', 'b', 'C']), (f'-{self.columns["Ana"].key}', ['b', 'a', 'C']),
            (self.columns['Expense'].key, ['a', 'b', 'C']), ('unknown', ['b', 'C', 'a']),
        ]:
            with self.subTest(sort=sort):
                self.assertEqual([str(row) for row in sort_rows(rows, columns, sort)], expected)


class TableChangeTests(TableTestCase):
    def test_outdated_row_is_rejected_and_other_rows_are_not(self):
        first, second = self.add(Expense='Hotel', Ana=1), self.add(Expense='Food', Ana=2)
        tables.update_row(self.actor, first, {'Ana': 3}, version=1)
        with self.assertRaises(ConflictError):
            tables.update_row(self.actor, first, {'Ana': 4}, version=1)
        tables.update_row(self.actor, second, {'Ana': 5}, version=1)
        self.assertEqual(self.get_totals()['columns'][self.columns['Ana'].key]['value'], '8.00')

    def test_history_has_the_author_and_the_cells(self):
        row = self.add(Expense='Hotel', Ana=1)
        self.share(self.board, self.bruno, 'editor')
        tables.update_row(Actor(self.bruno), row, {'Ana': '2.50', 'Paid': True, 'Expense': 'Hotel'}, 1)
        entry = ActivityEntry.objects.filter(object_uuid=row.uuid).first()
        self.assertEqual((entry.user, entry.card_uuid), (self.bruno, self.card.uuid))
        self.assertEqual([(change['label'], change.get('before'), change['after']) for change in entry.changes], [
            ('Ana', '1.00', '2.50'), ('Paid', None, 'Yes')])
        self.assertEqual(describe(entry), 'updated the row "Hotel" in the table of "Write the texts" (Ana, Paid)')
        total = ActivityEntry.objects.count()
        tables.update_row(self.actor, row, {'Ana': 2.5})
        self.assertEqual(ActivityEntry.objects.count(), total)

    def test_column_changes_keep_the_values_valid(self):
        self.add(Expense='Hotel', Ana='1.50', Kind='Hotel')
        for name, values in [
            ('Ana', {'type': 'text'}), ('Ana', {'decimal_places': 0}), ('Ana', {'summary': 'latest'}),
            ('Kind', {'options': ['Food']}), ('Kind', {'options': []}),
            ('Ana', {'name': 'BRUNO'}),
        ]:
            with self.subTest(name=name, values=values), self.assertRaises(ValidationError):
                tables.update_column(self.actor, self.columns[name], values)
            self.columns[name].refresh_from_db()
        tables.update_column(self.actor, self.columns['Ana'], {'name': 'Anna', 'decimal_places': 1})
        self.assertEqual(self.table.rows.get().values[self.columns['Ana'].key], '1.50')

    def test_deleting_columns(self):
        row = self.add(Expense='Hotel', Ana=1)
        tables.delete_column(self.actor, self.columns['Expense'])
        row.refresh_from_db()
        self.table.refresh_from_db()
        self.assertEqual(self.table.title_column, self.columns['Ana'])
        self.assertEqual(row.values, {self.columns['Ana'].key: '1.00'})
        entry = ActivityEntry.objects.filter(object_uuid=self.columns['Expense'].uuid, action='deleted').get()
        self.assertIn('Hotel', entry.changes[-1]['before'])
        for column in TableColumn.objects.filter(table=self.table)[1:]:
            tables.delete_column(self.actor, column)
        with self.assertRaises(ValidationError):
            tables.delete_column(self.actor, self.columns['Ana'])

    def test_read_only_members_archived_cards_and_second_table(self):
        row = self.add(Expense='Hotel')
        self.share(self.board, self.bruno, 'read_only')
        with self.assertRaises(PermissionDenied):
            tables.update_row(Actor(self.bruno), row, {'Ana': 1})
        with self.assertRaises(ValidationError):
            tables.create_table(self.actor, self.card, [{'name': 'x'}])
        services.archive(self.actor, self.card)
        with self.assertRaises(ValidationError):
            self.add(Expense='Late')


class TablePageTests(TableTestCase):
    def setUp(self):
        super().setUp()
        self.row = self.add(Expense='Hotel', Ana=1)
        self.urls = [
            reverse('table_manage', args=[self.table.uuid]), reverse('table_delete', args=[self.table.uuid]),
            reverse('table_column_create', args=[self.table.uuid]),
            reverse('table_column_manage', args=[self.table.uuid, self.columns['Ana'].uuid]),
            reverse('table_column_delete', args=[self.columns['Ana'].uuid]),
            reverse('table_row_create', args=[self.table.uuid]),
            reverse('table_row_manage', args=[self.table.uuid, self.row.uuid]),
            reverse('table_row_delete', args=[self.row.uuid]),
        ]

    def test_access(self):
        self.client.force_login(self.bruno)
        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)
                self.assertEqual(self.client.post(url).status_code, 404)
        self.share(self.board, self.bruno, 'read_only')
        for url in self.urls:
            with self.subTest(url=url, role='read_only'):
                self.assertEqual(self.client.get(url).status_code, 403)
        page = self.client.get(reverse('card_detail', args=[self.card.uuid]))
        self.assertContains(page, 'Hotel')
        self.assertNotContains(page, 'Add row')
        self.client.force_login(self.ana)
        for url in self.urls:
            with self.subTest(url=url, role='owner'):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_row_form(self):
        self.client.force_login(self.ana)
        field = TableRowForm.get_field_name(self.columns['Ana'])
        url = reverse('table_row_manage', args=[self.table.uuid, self.row.uuid])
        values = {TableRowForm.get_field_name(self.columns['Expense']): 'Hotel', 'version': 1}
        self.assertContains(self.client.post(url, {**values, field: 'x'}), 'Enter a number.')
        self.client.post(url, {**values, field: '1,234.50'})
        self.row.refresh_from_db()
        self.assertEqual(self.row.values[self.columns['Ana'].key], '1234.50')
        self.assertEqual(self.client.post(url, {**values, field: '2'}).status_code, 409)

    def test_board_displays_the_summaries(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse('board_detail', args=[self.board.uuid])), '<strong>1.00</strong>')
