from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser

from .models import StudentProfile


@override_settings(DATA_API_KEY="test-api-key")
class StudentDataAPITests(TestCase):
    def setUp(self):
        user = CustomUser.objects.create_user(
            username="api-student",
            password="test-password",
            full_name="Siswa API",
        )
        StudentProfile.objects.create(
            user=user,
            nis="S-100",
            nisn="N-100",
            gender=StudentProfile.Gender.MALE,
            class_name="7A",
            entry_year=2025,
        )

    def test_api_requires_bearer_key(self):
        response = self.client.get(reverse("api_student_list"))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response["WWW-Authenticate"], "Bearer")

    def test_returns_paginated_minimal_student_data(self):
        response = self.client.get(
            reverse("api_student_list"),
            HTTP_AUTHORIZATION="Bearer test-api-key",
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 1)
        self.assertIsNone(payload["next_offset"])
        student = payload["results"][0]
        self.assertEqual(student["full_name"], "Siswa API")
        self.assertEqual(student["class_name"], "7A")
        self.assertNotIn("address", student)
        self.assertNotIn("father_name", student)

    def test_invalid_page_size_is_rejected(self):
        response = self.client.get(
            reverse("api_student_list") + "?limit=101",
            HTTP_AUTHORIZATION="Bearer test-api-key",
        )

        self.assertEqual(response.status_code, 400)

    @override_settings(DATA_API_KEY="")
    def test_api_fails_closed_when_key_is_not_configured(self):
        response = self.client.get(
            reverse("api_student_list"),
            HTTP_AUTHORIZATION="Bearer test-api-key",
        )

        self.assertEqual(response.status_code, 503)
