"""Search of the cards, My cards and favorites, which cross all the boards of a person."""
from django.urls import reverse
from django.utils import timezone, translation

from boards import finding, services, tables
from boards.models import BoardPreference, Card
from boards.queries import search_cards
from boards.table_display import display_table
from core.actor import Actor
from core.testing import BoardTestCase
from tenancy.models import Organization


class FindingTests(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        other = Actor(self.bruno)
        self.hidden_board = services.create_board(
            other, Organization.objects.get(tenant=self.bruno.tenant), 'Website of Bruno')
        column = services.create_column(other, self.hidden_board, 'To do')
        self.hidden_card = services.create_card(
            other, column, 'Write the secret', assignees=[self.bruno], decision_request='Publish?')

    def find(self, text):
        return [card.title for card in search_cards(Card.objects.filter(column__board=self.board), text)]

    def test_accents_capital_letters_and_order_make_no_difference(self):
        services.create_card(self.actor, self.todo, 'Revisar o card\u00e1pio', description='Pre\u00e7os de ver\u00e3o')
        for text in ('cardapio', 'CARD\u00c1PIO', 'verao cardapio', 'precos revisar'):
            with self.subTest(text=text):
                self.assertEqual(self.find(text), ['Revisar o card\u00e1pio'])
        self.assertEqual(self.find('cardapio inverno'), [])

    def test_comments_checklists_and_tables_are_searched(self):
        table = tables.create_table(self.actor, self.card, [{'name': 'Expense'}])
        tables.create_rows(self.actor, table, [{'Expense': 'Hotel'}])
        for text in ('first comment', 'home', 'hotel', 'hotel home texts'):
            with self.subTest(text=text):
                self.assertEqual(self.find(text), ['Write the texts'])

    def test_search_finds_nothing_of_other_accounts(self):
        boards, cards, total = finding.search(self.ana, 'write')
        self.assertEqual(([card.title for card in cards], total), (['Write the texts'], 1))
        self.assertEqual([board.name for board in finding.search(self.ana, 'website')[0]], ['Website'])
        self.client.force_login(self.ana)
        self.assertNotContains(self.client.get(reverse('search'), {'q': 'write'}), 'secret')

    def test_archived_cards_and_cards_of_archived_columns_are_not_found(self):
        services.archive(self.actor, self.todo)
        self.assertEqual(finding.search(self.ana, 'texts')[2], 0)

    def test_my_cards_has_only_open_cards_and_visible_decisions(self):
        services.update_card(self.actor, self.card, {'assignees': [self.ana], 'due_date': timezone.localdate()})
        services.create_card(self.actor, self.todo, 'Finished', assignees=[self.ana], completed=True)
        services.create_card(self.actor, self.todo, 'Of nobody')
        self.assertEqual([card.title for card in finding.get_my_cards(self.ana)], ['Write the texts'])
        groups = finding.group_by_due_date(finding.get_my_cards(self.ana))
        self.assertEqual([str(group['name']) for group in groups], ['Today'])
        self.assertFalse(finding.get_pending_decisions(self.ana).exists())
        self.assertEqual(list(finding.get_pending_decisions(self.bruno)), [self.hidden_card])

    def test_favorites_belong_to_each_person(self):
        self.share(self.board, self.bruno, 'read_only')
        self.client.force_login(self.ana)
        self.client.post(reverse('board_favorite', args=[self.board.uuid]), {'favorite': 'true'})
        response = self.client.post(reverse('board_favorite', args=[self.hidden_board.uuid]), {'favorite': 'true'})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(finding.get_highlights(self.ana, [self.board])[0], [self.board])
        self.assertEqual(finding.get_highlights(self.bruno, [self.board])[0], [])
        self.assertEqual(BoardPreference.objects.filter(is_favorite=True).count(), 1)


class SearchResultTests(BoardTestCase):
    def setUp(self):
        self.actor = Actor(self.ana)
        self.client.force_login(self.ana)
        table = tables.create_table(self.actor, self.card, [
            {'name': 'Expense'}, {'name': 'Amount', 'type': 'number', 'decimal_places': 2, 'summary': 'sum'}])
        tables.create_rows(self.actor, table, [
            {'Expense': 'Ped\u00e1gio', 'Amount': '20.50'}, {'Expense': 'Jantar', 'Amount': '110.50'}])
        self.address = reverse('card_detail', args=[self.card.uuid])

    def get_display(self, **values):
        return self.client.get(self.address, values).context['table_display']

    def get_excerpt(self, text):
        card = finding.search(self.ana, text)[1][0]
        return getattr(card, 'excerpt_place', ''), getattr(card, 'excerpt', '')

    def test_results_display_where_the_words_were_found(self):
        services.update_card(self.actor, self.card, {'description': f'{"Long text. " * 30}**Invoice** <b>x</b>'})
        self.assertEqual(self.get_excerpt('pedagio'), ('Table', 'Ped\u00e1gio, Amount: 20.50'))
        self.assertEqual(self.get_excerpt('home'), ('Pages', 'Home'))
        self.assertEqual(self.get_excerpt('first comment'), ('Comment by ana', 'First comment'))
        place, excerpt = self.get_excerpt('invoice')
        self.assertEqual(place, 'Description')
        self.assertTrue(excerpt.startswith('...') and excerpt.endswith('Invoice <b>x</b>'))
        self.assertEqual(self.get_excerpt('texts'), ('', ''))

    def test_a_result_opens_without_the_saved_filter_which_can_be_restored(self):
        self.assertEqual(self.get_display(find='jantar')['found'], 1)
        found = self.get_display(match='pedagio')
        self.assertEqual((found['found'], found['search'], found['removed_search']), (2, '', 'jantar'))
        self.assertEqual(self.get_display()['removed_search'], 'jantar')
        found = self.get_display(find='jantar')
        self.assertEqual((found['found'], found['removed_search']), (1, ''))

    def test_filtered_sums_are_identified(self):
        self.assertContains(self.client.get(self.address, {'find': 'jantar'}), 'Filtered summary')
        self.assertNotContains(self.client.get(self.address, {'find': ''}), 'Filtered summary')

    def test_numbers_and_dates_are_found_in_the_format_of_the_reader(self):
        table = self.card.table
        tables.create_column(self.actor, table, {'name': 'Day', 'type': 'date'})
        tables.create_rows(self.actor, table, [{'Expense': 'Hotel', 'Amount': '1234.56', 'Day': '2027-02-10'}])
        table = type(table).objects.get(uuid=table.uuid)
        cases = [
            ('pt-br', '1.234,56', 1), ('pt-br', '1234,56', 1), ('pt-br', '1234.56', 1), ('pt-br', '20,5', 1),
            ('pt-br', '10/02/2027', 1), ('pt-br', '02/10/2027', 0), ('pt-br', '9.234,56', 0),
            ('en', '1,234.56', 1), ('en', '1234.56', 1), ('en', '02/10/2027', 1), ('en', '10/02/2027', 0),
        ]
        for language, text, expected in cases:
            with self.subTest(language=language, text=text), translation.override(language):
                self.assertEqual(finding.search(self.ana, text)[2], expected)
                self.assertEqual(display_table(table, search=text)['found'], expected)
