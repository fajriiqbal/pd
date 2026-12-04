from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from accounts.api_auth import api_key_required, parse_active_filter, parse_pagination

from .models import TeacherProfile


@require_GET
@api_key_required
def teacher_collection(request):
    pagination = parse_pagination(request)
    if pagination is None:
        return JsonResponse(
            {"detail": "Parameter limit harus 1-100 dan offset harus bilangan non-negatif."},
            status=400,
        )

    active_filter_is_valid, is_active = parse_active_filter(request)
    if not active_filter_is_valid:
        return JsonResponse(
            {"detail": "Parameter is_active harus true, false, atau all."},
            status=400,
        )

    limit, offset = pagination
    teachers = TeacherProfile.objects.select_related("user").order_by(
        "user__full_name",
        "pk",
    )
    if is_active is not None:
        teachers = teachers.filter(is_active=is_active)

    query = request.GET.get("q", "").strip()
    if query:
        teachers = teachers.filter(
            Q(user__full_name__icontains=query)
            | Q(nip__icontains=query)
            | Q(nuptk__icontains=query)
            | Q(subject__icontains=query)
            | Q(task__icontains=query)
        )

    count = teachers.count()
    results = [
        {
            "id": teacher.pk,
            "full_name": teacher.user.full_name,
            "nip": teacher.nip,
            "nuptk": teacher.nuptk,
            "subject": teacher.subject,
            "task": teacher.task,
            "placement": teacher.placement,
            "total_jtm": teacher.total_jtm,
            "gender": teacher.gender,
            "gender_label": teacher.get_gender_display(),
            "employment_status": teacher.employment_status,
            "employment_status_label": teacher.get_employment_status_display(),
            "madrasah_email": teacher.madrasah_email,
            "is_active": teacher.is_active,
        }
        for teacher in teachers[offset : offset + limit]
    ]
    next_offset = offset + len(results) if offset + len(results) < count else None

    return JsonResponse(
        {
            "count": count,
            "limit": limit,
            "offset": offset,
            "next_offset": next_offset,
            "results": results,
        }
    )
