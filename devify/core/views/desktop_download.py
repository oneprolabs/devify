from django.http import HttpResponseRedirect, JsonResponse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe

from core.services import get_desktop_download


@require_safe
@cache_control(no_store=True)
def desktop_download(request):
    return JsonResponse(get_desktop_download())


@require_safe
@cache_control(no_store=True)
def desktop_download_redirect(request):
    return HttpResponseRedirect(get_desktop_download()["download_url"])
