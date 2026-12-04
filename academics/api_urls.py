from django.urls import path

from . import api

from students import api as student_api
from teachers import api as teacher_api

urlpatterns = [
    path("students/", student_api.student_collection, name="api_student_list"),
    path("teachers/", teacher_api.teacher_collection, name="api_teacher_list"),
    path("subjects/", api.subject_collection, name="api_subject_list"),
    path("subjects/categories/", api.subject_categories, name="api_subject_categories"),
    path("subjects/<int:pk>/", api.subject_detail, name="api_subject_detail"),
]
