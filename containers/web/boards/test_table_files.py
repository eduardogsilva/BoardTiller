"""Import and export of rows, filters, and hidden or duplicated columns."""
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import translation

from boards import table_files, tables
from boards.models import TableRow
from boards.table_display import display_table
from core.testing import BoardTestCase
from core.actor import Actor


class TableFileTestCase(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.client.force_login(self.ana)
        self.table = tables.create_table(self.actor, self.card, [
            {'name': 'Expense'}, {'name': 'Amount', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'},
            {'name': 'Date', 'type': 'date'}, {'name': 'Paid', 'type': 'checkbox'}])

    def get_column(self, name):
        return self.table.columns.get(name=name)

    def get_values(self):
        names = {column.key: column.name for column in self.table.columns.all()}
        return [{names[key]: value for key, value in row.values.items()} for row in self.table.rows.all()]

    def load(self, text, **values):
        return table_files.import_rows(self.actor, self.table, text, **values)


class ImportTests(TableFileTestCase):
    def test_cells_copied_from_a_spreadsheet_use_the_format_of_the_language(self):
        with translation.override('pt-br'):
            total = self.load('expense\tAmount\tDate\tPaid\nHotel\tR$ 1.234,50\t31/12/2026\tsim\nFood\t10\t\tn\u00e3o')
        self.assertEqual(total, 2)
        self.assertEqual(self.get_values()[0], {
            'Expense': 'Hotel', 'Amount': '1234.50', 'Date': '2026-12-31', 'Paid': True})
        self.assertEqual(self.get_values()[1]['Amount'], '10.00')

    def test_one_invalid_row_adds_none_and_is_identified(self):
        with self.assertRaises(ValidationError) as caught:
            self.load('Expense,Amount,New\nHotel,10,a\nFood,ten,b', creates_columns=True)
        self.assertIn('Row 3, Amount', caught.exception.messages[0])
        self.assertFalse(TableRow.objects.exists())
        self.assertFalse(self.table.columns.filter(name='New').exists())

    def test_missing_columns_are_created_only_when_selected(self):
        text = 'Expense,Quantity,Note\nHotel,2,Near\nFood,3.5,'
        with self.assertRaises(ValidationError):
            self.load(text)
        self.load(text, creates_columns=True)
        self.assertEqual((self.get_column('Quantity').type, self.get_column('Quantity').decimal_places), ('number', 1))
        self.assertEqual(self.get_column('Note').type, 'text')

    def test_rows_without_names_fill_in_only_the_visible_columns(self):
        self.table.columns.filter(name__in=['Amount', 'Paid']).update(is_hidden=True)
        self.load('Hotel;12/31/2026', has_header=False)
        self.assertEqual(self.get_values(), [{'Expense': 'Hotel', 'Date': '2026-12-31'}])
        with self.assertRaises(ValidationError) as caught:
            self.load('Food;12/31/2026\nTaxi;10;12/31/2026', has_header=False)
        self.assertIn('hidden columns', caught.exception.messages[0])
        self.assertEqual(TableRow.objects.count(), 1)
        self.load('Expense;Amount\nFood;10')
        self.assertEqual(self.get_values()[1], {'Expense': 'Food', 'Amount': '10.00'})
        page = self.client.get(reverse('table_import', args=[self.table.uuid]))
        self.assertContains(page, 'this order: Expense, Date. Hidden columns are not filled in.')

    def test_rows_without_names_and_invalid_contents(self):
        self.assertEqual(self.load('Hotel;10\nFood;20', has_header=False), 2)
        for text in ('', 'Expense,Amount', 'Expense,Expense\na,b', 'Expense,Amount\nHotel,5,c'):
            with self.subTest(text=text), self.assertRaises(ValidationError):
                self.load(text)
        self.assertEqual(self.table.rows.count(), 2)

    def test_file_sent_by_the_page_and_permissions(self):
        address = reverse('table_import', args=[self.table.uuid])
        for user, status, total in ((self.bruno, 404, 0), (self.ana, 302, 1)):
            self.client.force_login(user)
            file = SimpleUploadedFile('rows.csv', 'Expense;Amount\nCaf\u00e9;5'.encode('cp1252'))
            self.assertEqual(self.client.post(address, {'file': file, 'has_header': 'on'}).status_code, status)
            self.assertEqual(self.table.rows.count(), total)
        self.assertEqual(self.get_values()[0]['Expense'], 'Caf\u00e9')


class ExportTests(TableFileTestCase):
    def test_formulas_are_protected_and_return_in_an_import(self):
        tables.create_rows(self.actor, self.table, [{'Expense': '=1+1', 'Amount': '-5'}, {'Expense': 'Hotel'}])
        text = table_files.export_rows(self.table)
        self.assertEqual(text.splitlines()[:2], ["\ufeffExpense,Amount,Date,Paid", "'=1+1,-5.00,,"])
        self.load(text.removeprefix('\ufeff'))
        self.assertEqual([row['Expense'] for row in self.get_values()], ['=1+1', 'Hotel', '=1+1', 'Hotel'])

    def test_only_people_who_view_the_card_export_it(self):
        address = reverse('table_export', args=[self.table.uuid])
        self.client.force_login(self.bruno)
        self.assertEqual(self.client.get(address).status_code, 404)
        self.share(self.board, self.bruno, 'read_only')
        response = self.client.get(address)
        self.assertIn('filename="write-the-texts.csv"', response['Content-Disposition'])


class DisplayTests(TableFileTestCase):
    def setUp(self):
        super().setUp()
        tables.create_rows(self.actor, self.table, [
            {'Expense': 'Caf\u00e9 da manh\u00e3', 'Amount': '10'}, {'Expense': 'Hotel', 'Amount': '100'},
            {'Expense': 'Caf\u00e9 da tarde', 'Amount': '5'}])
        self.table.refresh_from_db()

    def test_the_filter_sums_only_the_rows_found(self):
        found = display_table(self.table, search='CAFE')
        self.assertEqual([row['title'] for row in found['rows']], ['Caf\u00e9 da manh\u00e3', 'Caf\u00e9 da tarde'])
        self.assertIn('15.00', str(found['columns'][1]['summary']))
        self.assertIn('115.00', str(display_table(self.table)['columns'][1]['summary']))

    def test_hidden_columns_keep_their_values(self):
        tables.update_column(self.actor, self.get_column('Amount'), {'is_hidden': True})
        found = display_table(self.table)
        self.assertEqual([item['column'].name for item in found['columns']], ['Expense', 'Date', 'Paid'])
        self.assertEqual(found['hidden_columns'], 1)
        self.assertIn('100.00', table_files.export_rows(self.table))

    def test_duplicated_columns_have_the_values_of_the_original(self):
        copied = tables.duplicate_column(self.actor, self.get_column('Amount'), 'Amount (copy)')
        self.assertEqual([column.name for column in self.table.columns.all()],
                         ['Expense', 'Amount', 'Amount (copy)', 'Date', 'Paid'])
        self.table.refresh_from_db()
        self.assertEqual(self.table.totals['columns'][copied.key]['value'], '115.00')
