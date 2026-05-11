from app.db.pool import get_pool


def get_graph(request):
    return request.app.state.graph


def get_db_pool(request):
    return get_pool()
