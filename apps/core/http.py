from django.contrib import messages
from django.http import FileResponse

def require_school(request):
    """Return the active school, or flash an error and return None."""
    if request.school is None:
        messages.error(request, "Select a school first (top bar).")
        return None
    return request.school


def flash_form_errors(request, form):
    for field, errors in form.errors.items():
        prefix = "" if field == "__all__" else field + ": "
        for error in errors:
            messages.error(request, prefix + str(error))


def private_file_response(handle, content_type):
    response = FileResponse(handle, content_type=content_type)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response