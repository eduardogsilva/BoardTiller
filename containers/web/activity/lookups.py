from django.db.models import JSONField, Lookup


@JSONField.register_lookup
class ChangesField(Lookup):
    """Whether a list of changes has one with this name in "field"."""

    lookup_name = 'changes_field'
    prepare_rhs = False

    def get_db_prep_lookup(self, value, connection):
        return '%s', [value]

    def as_postgresql(self, compiler, connection):
        column, column_params = self.process_lhs(compiler, connection)
        value, value_params = self.process_rhs(compiler, connection)
        return f"{column} @> jsonb_build_array(jsonb_build_object('field', {value}::text))", [
            *column_params, *value_params]

    def as_sqlite(self, compiler, connection):
        column, column_params = self.process_lhs(compiler, connection)
        value, value_params = self.process_rhs(compiler, connection)
        return (f"EXISTS (SELECT 1 FROM json_each({column}) AS change "
                f"WHERE json_extract(change.value, '$.field') = {value})"), [*column_params, *value_params]
