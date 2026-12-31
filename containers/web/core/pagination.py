from django.core.paginator import Paginator

PAGE_SIZE = 25


def paginate(request, items):
    page = Paginator(items, PAGE_SIZE).get_page(request.GET.get('page'))
    parameters = request.GET.copy()
    parameters.pop('page', None)
    page.query = parameters.urlencode()
    return page
