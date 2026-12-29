"""Kleiner, token-authentifizierter Upload-Endpunkt für die Dokumenten-Inbox."""

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt

from contracts.documents import MAX_UPLOAD_SIZE
from contracts.inbox import duplicate_for, file_sha256

from .inbox_forms import InboxUploadForm
from .inbox_keys import authenticate_token

MAX_MULTIPART_OVERHEAD = 256 * 1024


@csrf_exempt
def upload_inbox_document(request):
    if request.method != "POST":
        response = JsonResponse({"error": "method_not_allowed"}, status=405)
        response["Allow"] = "POST"
        return response

    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    user = authenticate_token(token.strip()) if scheme.lower() == "bearer" else None
    if user is None:
        response = JsonResponse({"error": "invalid_or_revoked_token"}, status=401)
        response["WWW-Authenticate"] = "Bearer"
        return response

    content_length = request.META.get("CONTENT_LENGTH")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_SIZE + MAX_MULTIPART_OVERHEAD:
                return JsonResponse({"error": "file_too_large", "max_bytes": MAX_UPLOAD_SIZE}, status=413)
        except ValueError:
            return JsonResponse({"error": "invalid_content_length"}, status=400)

    upload = request.FILES.get("file")
    if upload is None:
        return JsonResponse({"error": "missing_file", "field": "file"}, status=400)
    form = InboxUploadForm(request.POST, request.FILES, owner=user)
    if not form.is_valid():
        errors = {name: [str(error) for error in values] for name, values in form.errors.items()}
        status = 413 if any(
            error.code == "document_too_large"
            for values in form.errors.as_data().values() for error in values
        ) else 400
        return JsonResponse({"error": "invalid_upload", "fields": errors}, status=status)

    digest = file_sha256(upload)
    duplicate = duplicate_for(user, digest)
    if duplicate:
        return JsonResponse({
            "error": "duplicate_document", "document_id": duplicate.pk,
            "status": duplicate.status,
        }, status=409)
    item = form.save()
    return JsonResponse({"id": item.pk, "status": item.status}, status=201)
