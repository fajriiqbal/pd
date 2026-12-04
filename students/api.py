from django.db.models import Q
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from accounts.api_auth import api_key_required, parse_active_filter, parse_pagination

from .models import StudentProfile


@require_GET
@api_key_required
def student_collection(request):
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
    students = StudentProfile.objects.select_related("user", "study_group").order_by(
        "user__full_name",
        "pk",
    )
    if is_active is not None:
        students = students.filter(is_active=is_active)

    query = request.GET.get("q", "").strip()
    if query:
        students = students.filter(
            Q(user__full_name__icontains=query)
            | Q(nis__icontains=query)
            | Q(nisn__icontains=query)
            | Q(class_name__icontains=query)
            | Q(study_group__name__icontains=query)
        )

    count = students.count()
    results = [
        {
            "id": student.pk,
            "nis": student.nis,
            "nisn": student.nisn,
            "full_name": student.user.full_name,
            "gender": student.gender,
            "gender_label": student.get_gender_display(),
            "class_name": student.current_class_label,
            "entry_year": student.entry_year,
            "is_active": student.is_active,
        }
        for student in students[offset : offset + limit]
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
