from core.crud import make_urls
from .definitions import MASTERS

app_name = "masters"
urlpatterns = make_urls(MASTERS)
