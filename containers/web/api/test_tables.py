from activity.models import ActivityEntry
from api.tests import ApiTestCase
from boards.models import TableRow


class TableApiTests(ApiTestCase):
    def setUp(self):
        self.assistant, self.key = self.create_assistant(scope=self.board)
        self.path = f'/cards/{self.card.uuid}/table'
        self.table = self.call('POST', self.path, {'show_row_summary': True, 'columns': [
            {'name': 'Expense'}, {'name': 'Ana', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'},
            {'name': 'Paid', 'type': 'checkbox'}]}).result
        self.rows_path = f'/tables/{self.table["uuid"]}/rows'

    def test_rows_are_added_read_and_changed(self):
        response = self.call('POST', self.rows_path, {'rows': [
            {'Expense': 'Hotel', 'Ana': 120.5, 'Paid': True}, {'expense': 'Food', 'ana': '9.50'}]})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.result['table']['summaries']['Ana']['value'], '130.00')
        row = response.result['rows'][1]
        self.assertEqual(row['values'], {'Expense': 'Food', 'Ana': '9.50', 'Paid': False})
        changed = self.call('PATCH', f'/table-rows/{row["uuid"]}', {'version': 1, 'values': {'Ana': 10}})
        self.assertEqual(changed.result['values']['Expense'], 'Food')
        conflict = self.call('PATCH', f'/table-rows/{row["uuid"]}', {'version': 1, 'values': {'Ana': 11}})
        self.assertEqual((conflict.status_code, conflict.result['code']), (409, 'version_conflict'))
        found = self.call('GET', self.path).result
        self.assertEqual([item['values']['Ana'] for item in found['rows']], ['120.50', '10.00'])
        self.assertEqual(found['grand_total'], {'sum': '130.50', 'selected': 1, 'total': 2})
        self.assertEqual(self.call('GET', f'/cards/{self.card.uuid}').result['table']['rows_total'], 2)
        self.assertEqual(self.call('DELETE', f'/table-rows/{row["uuid"]}').status_code, 204)
        entry = ActivityEntry.objects.filter(object_uuid=row['uuid']).first()
        self.assertEqual((entry.user, entry.action), (self.assistant.user, 'deleted'))

    def test_repeated_request_adds_the_rows_once(self):
        body = {'rows': [{'Expense': 'Hotel'}, {'Expense': 'Food'}]}
        first = self.call('POST', self.rows_path, body, **{'Idempotency-Key': 'rows-1'})
        second = self.call('POST', self.rows_path, body, **{'Idempotency-Key': 'rows-1'})
        self.assertEqual(first.result['rows'], second.result['rows'])
        self.assertEqual(TableRow.objects.count(), 2)

    def test_invalid_rows_add_none_and_name_the_column(self):
        response = self.call('POST', self.rows_path, {'rows': [{'Expense': 'Hotel'}, {'Ana': 'x'}]})
        self.assertEqual(response.status_code, 422)
        self.assertIn('rows[1].Ana', response.result['fields'])
        for rows in ([], [{'Expense': 'x'}] * 101):
            self.assertEqual(self.call('POST', self.rows_path, {'rows': rows}).status_code, 422)
        self.assertFalse(TableRow.objects.exists())

    def test_columns_and_options(self):
        columns = f'/tables/{self.table["uuid"]}/columns'
        created = self.call('POST', columns, {'name': 'Kind', 'type': 'option', 'options': ['Food', 'Hotel']})
        self.assertEqual(created.status_code, 201)
        path = f'/table-columns/{created.result["uuid"]}'
        self.assertEqual(self.call('PATCH', path, {'name': 'Category', 'position': 1}).result['name'], 'Category')
        table = self.call('PATCH', f'/tables/{self.table["uuid"]}', {'title_column': 'ana'}).result
        self.assertEqual([column['name'] for column in table['columns']], ['Ana', 'Expense', 'Category', 'Paid'])
        self.assertEqual(self.call('DELETE', path).status_code, 204)
        self.assertEqual(self.call('DELETE', f'/tables/{self.table["uuid"]}').status_code, 204)
        self.assertEqual(self.call('GET', self.path).status_code, 404)

    def test_access(self):
        row = self.call('POST', self.rows_path, {'rows': [{'Expense': 'Hotel'}]}).result['rows'][0]
        column = self.table['columns'][1]
        requests = [
            ('POST', self.rows_path, {'rows': [{'Expense': 'x'}]}), ('DELETE', f'/table-rows/{row["uuid"]}', None),
            ('PATCH', f'/table-rows/{row["uuid"]}', {'version': 1, 'values': {'Ana': 1}}),
            ('PATCH', f'/table-columns/{column["uuid"]}', {'name': 'x'}),
            ('DELETE', f'/table-columns/{column["uuid"]}', None), ('DELETE', f'/tables/{self.table["uuid"]}', None),
            ('PATCH', f'/tables/{self.table["uuid"]}', {'show_row_summary': False}),
            ('POST', f'/tables/{self.table["uuid"]}/columns', {'name': 'x'}),
        ]
        for name, role, status in (('Outsider', None, 404), ('Reader', 'read_only', 403)):
            assistant, key = self.create_assistant(name, self.board if role else None, role or 'editor')
            for method, path, body in requests:
                with self.subTest(name=name, method=method, path=path):
                    self.assertEqual(self.call(method, path, body, key).status_code, status)
            self.assertEqual(self.call('GET', self.path, key=key).status_code, 200 if role else 404)
