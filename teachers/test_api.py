from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import CustomUser

from .models import TeacherProfile


@override_settings(DATA_API_KEY="test-api-key")
class TeacherDataAPITests(TestCase):
    def setUp(self):
        user = CustomUser.objects.create_user(
            username="api-teacher",
            password="test-password",
            full_name="Guru API",
        )
        TeacherProfile.objects.create(
            user=user,
            nip="1980010101",
            gender=TeacherProfile.Gender.FEMALE,
            subject="Matematika",
            madrasah_email="guru@example.test",
        )

    def test_returns_teacher_data_without_private_address(self):
        response = self.client.get(
            reverse("api_teacher_list"),
            HTTP_AUTHORIZATION="Bearer test-api-key",
        )

        self.assertEqual(response.status_code, 200)
        teacher = response.json()["results"][0]
        self.assertEqual(teacher["full_name"], "Guru API")
        self.assertEqual(teacher["subject"], "Matematika")
        self.assertNotIn("address", teacher)
        self.assertNotIn("birth_date", teacher)
