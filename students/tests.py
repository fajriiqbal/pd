import shutil
from io import BytesIO
from pathlib import Path
import zipfile

from django.core import signing
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from academics.models import AcademicYear, SchoolClass, StudyGroup
from accounts.models import ActivityLog, CustomUser
from institution.models import SchoolIdentity
from teachers.models import TeacherAdditionalTask, TeacherProfile

from .import_utils import build_student_import_preview, execute_student_import
from .models import (
    PromotionRun,
    PromotionRunItem,
    StudentDocument,
    StudentAlumniArchive,
    StudentAlumniDocument,
    StudentAlumniValidation,
    StudentMutationRecord,
    StudentEnrollment,
    StudentProfile,
)
from .views import MUTATION_QR_SALT


try:
    from openpyxl import Workbook
except ImportError:  # pragma: no cover - dependency is required in runtime too
    Workbook = None


class StudentImportUtilsTests(TestCase):
    def setUp(self):
        AcademicYear.objects.create(
            name="2025/2026",
            start_date="2025-07-01",
            end_date="2026-06-30",
            is_active=True,
        )
        SchoolIdentity.objects.create(
            institution_name="MTs Sunan Kalijaga",
            npsn="12345678",
            nsm="MTs123456",
            legal_name="MTs Sunan Kalijaga Tulung",
            address="Jl. Pendidikan No. 1",
            village="Tulung",
            district="Kedungwaru",
            regency="Tulungagung",
            province="Jawa Timur",
            postal_code="66215",
        )

    def _build_workbook_file(self, sheet_title, headers, rows):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_title
        sheet.append(headers)

        for row in rows:
            sheet.append(row)

        file_obj = BytesIO()
        workbook.save(file_obj)
        file_obj.seek(0)
        file_obj.name = "import-siswa.xlsx"
        return file_obj

    def test_import_create_supports_common_header_variants(self):
        uploaded_file = self._build_workbook_file(
            sheet_title="Kelas 7 - 7B",
            headers=["NIS", "Nama Siswa", "NISN", "JK", "Tgl. Lahir", "Kelas/Rombel", "No. HP"],
            rows=[["1002", "Siti Aminah", "99887766", "P", "2013-02-01", "Kelas 7 - 7B", "08123456789"]],
        )

        preview = build_student_import_preview(uploaded_file, "rahasia123")

        self.assertTrue(preview["ok"])
        self.assertEqual(preview["summary"]["create_count"], 1)
        self.assertEqual(preview["summary"]["error_count"], 0)

        result = execute_student_import(preview)

        self.assertEqual(result["created"], 1)
        self.assertEqual(result["failed"], 0)

        student = StudentProfile.objects.select_related("user", "study_group", "study_group__school_class").get(
            nis="1002"
        )
        self.assertEqual(student.user.full_name, "Siti Aminah")
        self.assertEqual(student.user.phone_number, "08123456789")
        self.assertEqual(student.study_group.name, "7B")
        self.assertEqual(student.study_group.school_class.name, "Kelas 7")

    def test_import_create_allows_new_student_without_nis(self):
        uploaded_file = self._build_workbook_file(
            sheet_title="Kelas 8 - 8A",
            headers=["Nama Lengkap", "NISN", "Jenis Kelamin", "Tanggal Lahir"],
            rows=[["Ahmad Tanpa NIS", "88776655", "L", "2012-05-10"]],
        )

        preview = build_student_import_preview(uploaded_file, "rahasia123")

        self.assertTrue(preview["ok"])
        self.assertEqual(preview["summary"]["create_count"], 1)
        self.assertEqual(preview["summary"]["error_count"], 0)

        result = execute_student_import(preview)

        self.assertEqual(result["created"], 1)
        self.assertEqual(result["failed"], 0)

        student = StudentProfile.objects.select_related("user").get(nisn="88776655")
        self.assertTrue(student.nis.startswith("MTs12345624"))
        self.assertEqual(student.user.full_name, "Ahmad Tanpa NIS")

    def test_import_update_keeps_existing_nis_when_row_matches_by_nisn(self):
        user = CustomUser.objects.create_user(
            username="siswa-lama",
            password="rahasia123",
            full_name="Nama Lama",
            role=CustomUser.Role.STUDENT,
        )
        StudentProfile.objects.create(
            user=user,
            nis="1001",
            nisn="55667788",
            gender=StudentProfile.Gender.MALE,
            class_name="Kelas 7 - 7A",
            entry_year=2025,
            is_active=True,
        )

        uploaded_file = self._build_workbook_file(
            sheet_title="Kelas 7 - 7A",
            headers=["Nama Lengkap", "NISN", "Jenis Kelamin", "Tanggal Lahir", "Alamat"],
            rows=[["Nama Baru", "55667788", "L", "2012-04-12", "Alamat Baru"]],
        )

        preview = build_student_import_preview(uploaded_file, "rahasia123")

        self.assertTrue(preview["ok"])
        self.assertEqual(preview["summary"]["update_count"], 1)
        self.assertEqual(preview["summary"]["error_count"], 0)

        result = execute_student_import(preview)

        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["failed"], 0)

        student = StudentProfile.objects.select_related("user").get(nisn="55667788")
        self.assertEqual(student.nis, "1001")
        self.assertEqual(student.user.full_name, "Nama Baru")
        self.assertEqual(student.address, "Alamat Baru")

    def test_import_infers_entry_year_from_class_label(self):
        uploaded_file = self._build_workbook_file(
            sheet_title="Kelas 8 - 8A",
            headers=["Nama Lengkap", "NISN", "Jenis Kelamin", "Tanggal Lahir"],
            rows=[["Ahmad Angkatan 2024", "99887700", "L", "2012-05-10"]],
        )

        preview = build_student_import_preview(uploaded_file, "rahasia123")
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["summary"]["ready_count"], 1)
        self.assertEqual(preview["rows"][0]["entry_year"], 2024)

        result = execute_student_import(preview)
        self.assertEqual(result["created"], 1)
        student = StudentProfile.objects.get(nisn="99887700")
        self.assertEqual(student.entry_year, 2024)

    def test_import_uses_entry_year_column_when_present(self):
        uploaded_file = self._build_workbook_file(
            sheet_title="Kelas 7 - 7A",
            headers=["Nama Lengkap", "NISN", "Jenis Kelamin", "Tanggal Lahir", "Tahun Masuk"],
            rows=[["Ahmad Import Manual", "99887701", "L", "2012-05-10", "2026"]],
        )

        preview = build_student_import_preview(uploaded_file, "rahasia123")
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["rows"][0]["entry_year"], 2026)

        result = execute_student_import(preview)
        self.assertEqual(result["created"], 1)
        student = StudentProfile.objects.get(nisn="99887701")
        self.assertEqual(student.entry_year, 2026)
        self.assertTrue(student.nis.startswith("MTs12345626"))


class StudentListAndBulkDeleteTests(TestCase):
    def setUp(self):
        self.operator = CustomUser.objects.create_user(
            username="operator",
            password="rahasia123",
            full_name="Operator",
            role=CustomUser.Role.ADMIN,
        )
        self.client.force_login(self.operator)

        self.academic_year = AcademicYear.objects.create(
            name="2025/2026",
            start_date="2025-07-01",
            end_date="2026-06-30",
            is_active=True,
        )
        self.school_class_7 = SchoolClass.objects.create(name="Kelas 7", level_order=7)
        self.school_class_8 = SchoolClass.objects.create(name="Kelas 8", level_order=8)
        self.group_7a = StudyGroup.objects.create(
            academic_year=self.academic_year,
            school_class=self.school_class_7,
            name="7A",
        )
        self.group_8a = StudyGroup.objects.create(
            academic_year=self.academic_year,
            school_class=self.school_class_8,
            name="8A",
        )
        headmaster_user = CustomUser.objects.create_user(
            username="kamad",
            password="rahasia123",
            full_name="Kepala Madrasah",
            role=CustomUser.Role.TEACHER,
        )
        self.headmaster = TeacherProfile.objects.create(
            user=headmaster_user,
            gender=TeacherProfile.Gender.MALE,
            birth_place="Tulung",
            birth_date="1980-01-01",
            address="Alamat kepala madrasah",
        )
        TeacherAdditionalTask.objects.create(
            teacher=self.headmaster,
            name="Kepala Madrasah",
            task_type=TeacherAdditionalTask.TaskType.LEADERSHIP,
            description="Penanggung jawab utama madrasah",
            is_active=True,
        )
        SchoolIdentity.objects.create(
            institution_name="MTs Sunan Kalijaga",
            npsn="12345678",
            nsm="MTs123456",
            legal_name="MTs Sunan Kalijaga Tulung",
            address="Jl. Pendidikan No. 1",
            village="Tulung",
            district="Kedungwaru",
            regency="Tulungagung",
            province="Jawa Timur",
            postal_code="66215",
            phone_number="08123456789",
            email="admin@mts.example",
            website="https://mts.example",
            principal_name="Ahmad Suyuti",
            principal_nip="197001012000031001",
            operator_name="Siti Aminah",
            operator_phone="08129876543",
            letter_footer="Melayani dengan cepat dan tepat",
        )
        self.student_7a = self._create_student(
            username="siswa-7a",
            full_name="Siswa Kelas Tujuh",
            nis="7001",
            nisn="700100",
            study_group=self.group_7a,
            is_active=True,
        )
        self.student_8a_without_nis = self._create_student(
            username="siswa-8a",
            full_name="Siswa Tanpa NIS",
            nis=None,
            nisn="800100",
            study_group=self.group_8a,
            is_active=False,
        )

    def _create_student(self, username, full_name, nis, nisn, study_group, is_active):
        user = CustomUser.objects.create_user(
            username=username,
            password="rahasia123",
            full_name=full_name,
            role=CustomUser.Role.STUDENT,
        )
        level_to_entry_year = {
            7: 2025,
            8: 2024,
            9: 2023,
        }
        return StudentProfile.objects.create(
            user=user,
            nis=nis,
            nisn=nisn,
            gender=StudentProfile.Gender.MALE,
            class_name=study_group.name,
            study_group=study_group,
            entry_year=level_to_entry_year.get(study_group.school_class.level_order, 2025),
            is_active=is_active,
        )

    def test_student_list_shows_only_active_students_even_with_inactive_status_filter(self):
        response = self.client.get(
            reverse("students:list"),
            {
                "class": str(self.school_class_7.id),
                "nis_status": "filled",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Siswa Kelas Tujuh")
        self.assertNotContains(response, "Siswa Tanpa NIS")

        inactive_filter_response = self.client.get(
            reverse("students:list"),
            {"status": "inactive"},
        )
        self.assertEqual(inactive_filter_response.status_code, 200)
        self.assertNotContains(inactive_filter_response, "Siswa Tanpa NIS")
        self.assertContains(inactive_filter_response, "Siswa Kelas Tujuh")

        self.assertTrue(self.student_8a_without_nis.nis)
        self.assertTrue(self.student_8a_without_nis.nis.startswith("MTs12345624"))
        self.assertEqual(len(self.student_8a_without_nis.nis), len("MTs12345624") + 4)
        self.assertEqual(self.student_8a_without_nis.entry_year, 2024)

    def test_student_list_paginates_and_preserves_filters(self):
        for index in range(26):
            self._create_student(
                username=f"pagination-{index:02d}",
                full_name=f"Pagination Siswa {index:02d}",
                nis=f"pagination-nis-{index:02d}",
                nisn=f"pagination-nisn-{index:02d}",
                study_group=self.group_7a,
                is_active=True,
            )

        list_url = reverse("students:list")
        filters = {
            "q": "Pagination",
            "class": str(self.school_class_7.pk),
        }
        first_page = self.client.get(list_url, filters)

        self.assertEqual(first_page.status_code, 200)
        self.assertEqual(first_page.context["page_obj"].number, 1)
        self.assertEqual(first_page.context["page_obj"].paginator.count, 26)
        self.assertEqual(len(first_page.context["students"]), 25)
        self.assertContains(first_page, "Menampilkan 1–25 dari 26 siswa aktif")

        second_page = self.client.get(list_url, {**filters, "page": "2"})

        self.assertEqual(second_page.status_code, 200)
        self.assertEqual(second_page.context["page_obj"].number, 2)
        self.assertEqual(len(second_page.context["students"]), 1)
        self.assertContains(
            second_page,
            f"?q=Pagination&amp;class={self.school_class_7.pk}&amp;page=1",
        )

    def test_manual_student_form_saves_and_displays_boarding_school_name(self):
        response = self.client.post(
            reverse("students:add"),
            {
                "full_name": "Siswa Mondok",
                "username": "siswa-mondok",
                "email": "",
                "phone_number": "",
                "password": "rahasia123",
                "is_school_active": "on",
                "nis": "",
                "nisn": "",
                "gender": StudentProfile.Gender.MALE,
                "class_name": "7A",
                "study_group": "",
                "entry_year": "2025",
                "is_active": "on",
                "boarding_school_name": "Pondok Pesantren Al-Ikhlas",
            },
        )

        self.assertRedirects(response, reverse("students:list"))
        student = StudentProfile.objects.get(user__username="siswa-mondok")
        self.assertEqual(student.boarding_school_name, "Pondok Pesantren Al-Ikhlas")

        list_response = self.client.get(reverse("students:list"))
        self.assertContains(list_response, "Pondok Pesantren Al-Ikhlas")

        response = self.client.post(
            reverse("students:edit", args=[student.pk]),
            {
                "form_type": "profile",
                "full_name": "Siswa Mondok",
                "username": "siswa-mondok",
                "email": "",
                "phone_number": "",
                "password": "",
                "is_school_active": "on",
                "nis": student.nis or "",
                "nisn": "",
                "gender": StudentProfile.Gender.MALE,
                "class_name": "7A",
                "study_group": "",
                "entry_year": "2025",
                "is_active": "on",
                "boarding_school_name": "",
            },
        )

        self.assertRedirects(response, reverse("students:edit", args=[student.pk]))
        student.refresh_from_db()
        self.assertEqual(student.boarding_school_name, "")

    def test_manual_entry_year_takes_priority_over_class_label(self):
        user = CustomUser.objects.create_user(
            username="siswa-classname",
            password="rahasia123",
            full_name="Siswa Classname",
            role=CustomUser.Role.STUDENT,
        )
        student = StudentProfile.objects.create(
            user=user,
            nis=None,
            nisn="880011",
            gender=StudentProfile.Gender.MALE,
            class_name="8A",
            study_group=None,
            entry_year=2026,
            is_active=True,
        )

        self.assertEqual(student.entry_year, 2026)
        self.assertTrue(student.nis.startswith("MTs12345626"))
        self.assertEqual(len(student.nis), len("MTs12345626") + 4)

    def test_existing_nis_stays_locked_when_entry_year_changes(self):
        user = CustomUser.objects.create_user(
            username="siswa-manual-class",
            password="rahasia123",
            full_name="Siswa Manual Class",
            role=CustomUser.Role.STUDENT,
        )
        student = StudentProfile.objects.create(
            user=user,
            nis=None,
            nisn="880012",
            gender=StudentProfile.Gender.FEMALE,
            class_name="9A",
            study_group=None,
            entry_year=2023,
            is_active=True,
        )

        self.assertEqual(student.entry_year, 2023)
        self.assertTrue(student.nis.startswith("MTs12345623"))
        self.assertEqual(len(student.nis), len("MTs12345623") + 4)

        original_nis = student.nis
        student.entry_year = 2026
        student.save(update_fields=["entry_year"])
        student.refresh_from_db()

        self.assertEqual(student.entry_year, 2026)
        self.assertEqual(student.nis, original_nis)

    def test_first_class_seven_student_gets_sequence_0001(self):
        user = CustomUser.objects.create_user(
            username="siswa-7baru",
            password="rahasia123",
            full_name="Siswa Kelas Tujuh Baru",
            role=CustomUser.Role.STUDENT,
        )
        student = StudentProfile.objects.create(
            user=user,
            nis=None,
            nisn="770011",
            gender=StudentProfile.Gender.MALE,
            class_name="7A",
            study_group=self.group_7a,
            entry_year=2025,
            is_active=True,
        )

        self.assertEqual(student.entry_year, 2025)
        self.assertTrue(student.nis.startswith("MTs123456250001"))
        self.assertEqual(len(student.nis), len("MTs123456250001"))

    def test_student_list_rombel_options_follow_selected_class_and_show_student_totals(self):
        group_7b = StudyGroup.objects.create(
            academic_year=self.academic_year,
            school_class=self.school_class_7,
            name="7B",
        )
        self._create_student(
            username="siswa-7b",
            full_name="Siswa Kelas Tujuh B",
            nis="7002",
            nisn="700200",
            study_group=group_7b,
            is_active=True,
        )

        response = self.client.get(reverse("students:list"), {"class": str(self.school_class_7.id)})
        html = response.content.decode()
        select_start = html.index('id="study-group-filter"')
        select_end = html.index("</select>", select_start)
        study_group_select_html = html[select_start:select_end]

        def option_html(option_value):
            marker = f'value="{option_value}"'
            marker_index = study_group_select_html.index(marker)
            option_start = study_group_select_html.rfind("<option", 0, marker_index)
            option_end = study_group_select_html.find("</option>", marker_index) + len("</option>")
            return study_group_select_html[option_start:option_end]

        group_7a_option = option_html(self.group_7a.id)
        group_7b_option = option_html(group_7b.id)

        self.assertIn("7A - 1 siswa", " ".join(group_7a_option.split()))
        self.assertIn("7B - 1 siswa", " ".join(group_7b_option.split()))
        self.assertNotIn("hidden disabled", group_7a_option)
        self.assertNotIn("hidden disabled", group_7b_option)
        self.assertNotIn(f'value="{self.group_8a.id}"', study_group_select_html)

    def test_student_list_ignores_study_group_that_does_not_match_selected_class(self):
        response = self.client.get(
            reverse("students:list"),
            {
                "class": str(self.school_class_7.id),
                "study_group": str(self.group_8a.id),
            },
        )

        self.assertEqual(response.context["study_group_id"], "")
        self.assertContains(response, "Siswa Kelas Tujuh")
        self.assertNotContains(response, "Siswa Tanpa NIS")

    def test_promotion_workflow_creates_draft_and_executes_student_move(self):
        target_year = AcademicYear.objects.create(
            name="2026/2027",
            start_date="2026-07-01",
            end_date="2027-06-30",
        )
        target_group_8a = StudyGroup.objects.create(
            academic_year=target_year,
            school_class=self.school_class_8,
            name="8A",
        )

        response = self.client.post(
            reverse("students:promotion_create"),
            {
                "source_academic_year": str(self.academic_year.id),
                "target_academic_year": str(target_year.id),
                "source_school_class": str(self.school_class_7.id),
                "source_study_group": "",
            },
        )

        promotion_run = PromotionRun.objects.get()
        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        self.assertEqual(self.client.get(reverse("students:promotion_list")).status_code, 200)
        detail_response = self.client.get(reverse("students:promotion_detail", args=[promotion_run.pk]))
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, "Preview kenaikan kelas")
        self.assertContains(detail_response, "8A")
        item = promotion_run.items.get()
        self.assertEqual(item.student, self.student_7a)
        self.assertEqual(item.action, PromotionRunItem.Action.PROMOTE)
        self.assertEqual(item.target_study_group, target_group_8a)

        response = self.client.post(
            reverse("students:promotion_execute", args=[promotion_run.pk]),
            {
                f"action_{item.pk}": PromotionRunItem.Action.PROMOTE,
                f"target_group_{item.pk}": str(target_group_8a.pk),
                f"notes_{item.pk}": "Naik sesuai rombel paralel.",
            },
        )

        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        self.student_7a.refresh_from_db()
        promotion_run.refresh_from_db()
        self.assertEqual(self.student_7a.study_group, target_group_8a)
        self.assertEqual(self.student_7a.class_name, "8A")
        self.assertEqual(promotion_run.status, PromotionRun.Status.EXECUTED)

        source_enrollment = StudentEnrollment.objects.get(
            student=self.student_7a,
            academic_year=self.academic_year,
        )
        target_enrollment = StudentEnrollment.objects.get(
            student=self.student_7a,
            academic_year=target_year,
        )
        self.assertEqual(source_enrollment.study_group, self.group_7a)
        self.assertEqual(target_enrollment.study_group, target_group_8a)
        self.assertEqual(target_enrollment.previous_enrollment, source_enrollment)

    def test_promotion_workflow_graduates_last_class_without_target_group(self):
        self.student_8a_without_nis.is_active = True
        self.student_8a_without_nis.save(update_fields=["is_active"])
        target_year = AcademicYear.objects.create(
            name="2026/2027",
            start_date="2026-07-01",
            end_date="2027-06-30",
        )

        response = self.client.post(
            reverse("students:promotion_create"),
            {
                "source_academic_year": str(self.academic_year.id),
                "target_academic_year": str(target_year.id),
                "source_school_class": str(self.school_class_8.id),
                "source_study_group": "",
            },
        )

        promotion_run = PromotionRun.objects.get()
        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        item = promotion_run.items.get()
        self.assertEqual(item.action, PromotionRunItem.Action.GRADUATE)
        self.assertIsNone(item.target_study_group)

        response = self.client.post(
            reverse("students:promotion_execute", args=[promotion_run.pk]),
            {
                f"action_{item.pk}": PromotionRunItem.Action.GRADUATE,
                f"target_group_{item.pk}": "",
                f"notes_{item.pk}": "Lulus.",
            },
        )

        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        self.student_8a_without_nis.refresh_from_db()
        self.assertFalse(self.student_8a_without_nis.is_active)
        self.assertIsNone(self.student_8a_without_nis.study_group)

        target_enrollment = StudentEnrollment.objects.get(
            student=self.student_8a_without_nis,
            academic_year=target_year,
        )
        self.assertEqual(target_enrollment.status, StudentEnrollment.Status.GRADUATED)
        alumni = StudentAlumniArchive.objects.get(student=self.student_8a_without_nis)
        self.assertEqual(alumni.full_name, "Siswa Tanpa NIS")
        self.assertEqual(alumni.graduation_status, StudentAlumniArchive.GraduationStatus.GRADUATED)

    def test_promotion_history_can_be_deleted_from_list(self):
        target_year = AcademicYear.objects.create(
            name="2026/2027",
            start_date="2026-07-01",
            end_date="2027-06-30",
        )
        promotion_run = PromotionRun.objects.create(
            source_academic_year=self.academic_year,
            target_academic_year=target_year,
            created_by=self.operator,
            status=PromotionRun.Status.EXECUTED,
            summary={"total": 1},
        )
        item = PromotionRunItem.objects.create(
            promotion_run=promotion_run,
            student=self.student_7a,
            source_study_group=self.group_7a,
            target_study_group=self.group_8a,
            action=PromotionRunItem.Action.PROMOTE,
        )

        response = self.client.post(reverse("students:promotion_delete", args=[promotion_run.pk]), follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Riwayat kenaikan kelas 2025/2026 ke 2026/2027 berhasil dihapus.")
        self.assertFalse(PromotionRun.objects.filter(pk=promotion_run.pk).exists())
        self.assertFalse(PromotionRunItem.objects.filter(pk=item.pk).exists())

    def test_outbound_mutation_generates_pdf_letter(self):
        mutation = StudentMutationRecord.objects.create(
            student=self.student_7a,
            direction=StudentMutationRecord.Direction.OUTBOUND,
            mutation_date="2026-04-23",
            origin_school_name="MTs Asal",
            origin_school_npsn="12345678",
            destination_school_name="MTs Tujuan",
            destination_school_npsn="87654321",
            reason="Pindah domisili",
            notes="Surat otomatis",
            created_by=self.operator,
        )

        response = self.client.get(reverse("students:mutation_letter", args=[mutation.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("attachment; filename=", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertIn(b"MTS SUNAN KALIJAGA", response.content)
        self.assertIn(b"Jl. Pendidikan No. 1", response.content)
        self.assertIn(b"197001012000031001", response.content)

    def test_public_mutation_letter_url_returns_pdf(self):
        mutation = StudentMutationRecord.objects.create(
            student=self.student_7a,
            direction=StudentMutationRecord.Direction.OUTBOUND,
            mutation_date="2026-04-23",
            origin_school_name="MTs Asal",
            origin_school_npsn="12345678",
            destination_school_name="MTs Tujuan",
            destination_school_npsn="87654321",
            reason="Pindah domisili",
            notes="Surat otomatis",
            created_by=self.operator,
        )
        token = signing.Signer(salt=MUTATION_QR_SALT).sign(str(mutation.pk))

        response = self.client.get(reverse("students:mutation_letter_public", args=[token]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertIn("inline; filename=", response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"%PDF-"))
        self.assertIn(b"MTS SUNAN KALIJAGA", response.content)

    def test_promotion_workflow_allows_same_year_graduation_for_terminal_class(self):
        school_class_9 = SchoolClass.objects.create(name="Kelas 9", level_order=9)
        group_9a = StudyGroup.objects.create(
            academic_year=self.academic_year,
            school_class=school_class_9,
            name="9A",
        )
        user = CustomUser.objects.create_user(
            username="siswa-9a",
            password="rahasia123",
            full_name="Siswa Kelas Sembilan",
            role=CustomUser.Role.STUDENT,
        )
        student_9a = StudentProfile.objects.create(
            user=user,
            nis="9001",
            nisn="900100",
            gender=StudentProfile.Gender.FEMALE,
            class_name="9A",
            study_group=group_9a,
            entry_year=2023,
            is_active=True,
        )

        response = self.client.post(
            reverse("students:promotion_create"),
            {
                "source_academic_year": str(self.academic_year.id),
                "target_academic_year": str(self.academic_year.id),
                "source_school_class": str(school_class_9.id),
                "source_study_group": "",
            },
        )

        promotion_run = PromotionRun.objects.get()
        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        item = promotion_run.items.get()
        self.assertEqual(item.action, PromotionRunItem.Action.GRADUATE)

        response = self.client.post(
            reverse("students:promotion_execute", args=[promotion_run.pk]),
            {
                f"action_{item.pk}": PromotionRunItem.Action.GRADUATE,
                f"target_group_{item.pk}": "",
                f"notes_{item.pk}": "Kelulusan semester 2.",
            },
        )

        self.assertRedirects(response, reverse("students:promotion_detail", args=[promotion_run.pk]))
        student_9a.refresh_from_db()
        self.assertFalse(student_9a.is_active)
        self.assertIsNone(student_9a.study_group)
        self.assertEqual(StudentEnrollment.objects.filter(student=student_9a).count(), 1)
        enrollment = StudentEnrollment.objects.get(student=student_9a)
        self.assertEqual(enrollment.status, StudentEnrollment.Status.GRADUATED)
        alumni = StudentAlumniArchive.objects.get(student=student_9a)
        self.assertEqual(alumni.graduation_year, 2026)
        self.assertEqual(alumni.class_name, "9A")

    def test_alumni_pages_render_and_accept_documents(self):
        graduation_year = 2026
        alumni = StudentAlumniArchive.objects.create(
            student=self.student_7a,
            full_name=self.student_7a.user.full_name,
            nis=self.student_7a.nis or "",
            nisn=self.student_7a.nisn or "",
            gender=self.student_7a.gender,
            class_name=self.student_7a.class_name,
            entry_year=self.student_7a.entry_year,
            graduation_year=graduation_year,
        )

        response = self.client.get(reverse("students:alumni_list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Arsip alumni")

        detail_response = self.client.get(reverse("students:alumni_detail", args=[alumni.pk]))
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, self.student_7a.user.full_name)

        doc_file = SimpleUploadedFile("ijazah.pdf", b"pdf-data", content_type="application/pdf")
        upload_response = self.client.post(
            reverse("students:alumni_document_add", args=[alumni.pk]),
            {
                "document_type": StudentAlumniDocument.DocumentType.DIPLOMA,
                "title": "Scan ijazah",
                "notes": "Berkas final",
                "file": doc_file,
            },
        )
        self.assertRedirects(upload_response, reverse("students:alumni_detail", args=[alumni.pk]))
        self.assertEqual(alumni.documents.count(), 1)

    def test_alumni_pages_are_admin_only(self):
        alumni = StudentAlumniArchive.objects.create(
            student=self.student_7a,
            full_name=self.student_7a.user.full_name,
            nis=self.student_7a.nis or "",
            nisn=self.student_7a.nisn or "",
            gender=self.student_7a.gender,
            class_name=self.student_7a.class_name,
            entry_year=self.student_7a.entry_year,
            graduation_year=2026,
        )

        self.client.logout()
        self.client.force_login(self.student_7a.user)

        list_response = self.client.get(reverse("students:alumni_list"))
        detail_response = self.client.get(reverse("students:alumni_detail", args=[alumni.pk]))
        validation_response = self.client.get(reverse("students:alumni_validation_list"))

        self.assertEqual(list_response.status_code, 403)
        self.assertEqual(detail_response.status_code, 403)
        self.assertEqual(validation_response.status_code, 403)

    def test_alumni_validation_updates_status_and_lists_alumni(self):
        alumni = StudentAlumniArchive.objects.create(
            student=self.student_7a,
            full_name=self.student_7a.user.full_name,
            nis=self.student_7a.nis or "",
            nisn=self.student_7a.nisn or "",
            birth_date=self.student_7a.birth_date,
            father_name=self.student_7a.father_name,
            gender=self.student_7a.gender,
            class_name=self.student_7a.class_name,
            entry_year=self.student_7a.entry_year,
            graduation_year=2026,
        )

        response = self.client.post(
            reverse("students:alumni_validation_update", args=[alumni.pk]),
            {
                "government_name": alumni.full_name,
                "government_nisn": alumni.nisn or "",
                "government_birth_date": alumni.birth_date.strftime("%Y-%m-%d") if alumni.birth_date else "",
                "government_father_name": alumni.father_name or "",
                "diploma_name": alumni.full_name,
                "family_card_name": alumni.full_name,
                "birth_certificate_name": alumni.full_name,
                "notes": "Semua identik",
            },
        )

        self.assertRedirects(response, reverse("students:alumni_detail", args=[alumni.pk]))
        validation = StudentAlumniValidation.objects.get(alumni=alumni)
        self.assertEqual(validation.status, StudentAlumniValidation.Status.MATCH)
        self.assertEqual(validation.government_nisn, alumni.nisn or "")
        self.assertEqual(validation.government_father_name, alumni.father_name or "")

        list_response = self.client.get(reverse("students:alumni_validation_list"))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, self.student_7a.user.full_name)

    def test_student_mutation_outbound_creates_archive_and_disables_student(self):
        original_nis = self.student_7a.nis
        response = self.client.post(
            reverse("students:mutation_add"),
            {
                "student": str(self.student_7a.pk),
                "direction": StudentMutationRecord.Direction.OUTBOUND,
                "mutation_date": "2026-04-23",
                "origin_school_name": "MTs Asal",
                "origin_school_npsn": "12345678",
                "destination_school_name": "MTs Tujuan",
                "destination_school_npsn": "87654321",
                "origin_study_group": str(self.group_7a.pk),
                "destination_study_group": "",
                "reason": "Pindah domisili keluarga",
                "notes": "Berkas diterima lengkap",
            },
        )

        self.assertRedirects(response, reverse("students:detail", args=[self.student_7a.pk]))
        self.student_7a.refresh_from_db()
        self.assertFalse(self.student_7a.is_active)
        self.assertIsNone(self.student_7a.study_group)

        mutation = StudentMutationRecord.objects.get(student=self.student_7a)
        self.assertEqual(mutation.direction, StudentMutationRecord.Direction.OUTBOUND)
        alumni = StudentAlumniArchive.objects.get(student=self.student_7a)
        self.assertEqual(alumni.nis, original_nis)
        self.assertEqual(alumni.graduation_status, StudentAlumniArchive.GraduationStatus.TRANSFERRED)

    def test_inbound_mutation_restores_previous_nis_from_archive(self):
        original_nis = self.student_7a.nis
        StudentAlumniArchive.objects.create(
            student=self.student_7a,
            full_name=self.student_7a.user.full_name,
            nis=original_nis or "",
            nisn=self.student_7a.nisn or "",
            gender=self.student_7a.gender,
            class_name=self.student_7a.class_name,
            entry_year=self.student_7a.entry_year,
            graduation_year=2026,
            graduation_status=StudentAlumniArchive.GraduationStatus.TRANSFERRED,
        )
        StudentProfile.objects.filter(pk=self.student_7a.pk).update(nis=None)
        self.student_7a.refresh_from_db()
        self.assertIsNone(self.student_7a.nis)

        response = self.client.post(
            reverse("students:mutation_add"),
            {
                "student": str(self.student_7a.pk),
                "direction": StudentMutationRecord.Direction.INBOUND,
                "mutation_date": "2026-04-23",
                "origin_school_name": "MTs Asal",
                "origin_school_npsn": "12345678",
                "destination_school_name": "",
                "destination_school_npsn": "",
                "origin_study_group": "",
                "destination_study_group": str(self.group_8a.pk),
                "reason": "Kembali mutasi masuk",
                "notes": "NIS harus dipulihkan dari arsip",
            },
        )

        self.assertRedirects(response, reverse("students:detail", args=[self.student_7a.pk]))
        self.student_7a.refresh_from_db()
        self.assertEqual(self.student_7a.nis, original_nis)
        self.assertTrue(self.student_7a.is_active)
        self.assertEqual(self.student_7a.study_group, self.group_8a)

    def test_bulk_delete_removes_selected_students_and_their_users(self):
        response = self.client.post(
            reverse("students:bulk_delete"),
            {"selected_students": [str(self.student_8a_without_nis.pk)]},
        )

        self.assertRedirects(response, reverse("students:list"))
        self.assertFalse(StudentProfile.objects.filter(pk=self.student_8a_without_nis.pk).exists())
        self.assertFalse(CustomUser.objects.filter(username="siswa-8a").exists())
        self.assertTrue(StudentProfile.objects.filter(pk=self.student_7a.pk).exists())

    def test_student_edit_page_uses_tabbed_profile_layout(self):
        response = self.client.get(reverse("students:edit", args=[self.student_7a.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Data siswa")
        self.assertContains(response, "Data orang tua")
        self.assertContains(response, "Data alamat")
        self.assertContains(response, "Upload berkas")
        self.assertContains(response, "Status keluarga")

    def test_student_document_upload_and_delete_workflow(self):
        file_obj = SimpleUploadedFile("kk.pdf", b"file-data", content_type="application/pdf")
        upload_response = self.client.post(
            reverse("students:edit", args=[self.student_7a.pk]),
            {
                "form_type": "upload-berkas",
                "document_type": "kk",
                "title": "Scan KK",
                "notes": "Dokumen keluarga",
                "file": file_obj,
            },
        )

        self.assertRedirects(upload_response, reverse("students:edit", args=[self.student_7a.pk]))
        self.assertEqual(self.student_7a.documents.count(), 1)

        document = self.student_7a.documents.get()
        delete_response = self.client.post(
            reverse("students:attachment_delete", args=[self.student_7a.pk, document.pk])
        )

        self.assertRedirects(delete_response, reverse("students:edit", args=[self.student_7a.pk]))
        self.assertEqual(self.student_7a.documents.count(), 0)
        self.assertTrue(ActivityLog.objects.filter(module="Berkas Siswa", action="upload").exists())
        self.assertTrue(ActivityLog.objects.filter(module="Berkas Siswa", action="delete").exists())


class StudentBackupRestoreTests(TestCase):
    def setUp(self):
        self.media_root = Path(__file__).resolve().parents[1] / "media" / ".tmp_test_media"
        self.media_root.mkdir(parents=True, exist_ok=True)
        self.media_override = override_settings(MEDIA_ROOT=self.media_root)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)
        self.addCleanup(shutil.rmtree, self.media_root, True)

        self.operator = CustomUser.objects.create_user(
            username="operator-backup",
            password="rahasia123",
            full_name="Operator Backup",
            role=CustomUser.Role.ADMIN,
        )
        self.client.force_login(self.operator)
        SchoolIdentity.objects.update_or_create(
            pk=1,
            defaults={
                "institution_name": "MTs Sunan Kalijaga",
                "npsn": "12345678",
                "address": "Jl. Raya",
                "district": "Tulung",
                "regency": "Tulung",
                "province": "Jawa Tengah",
                "principal_name": "Kepala",
                "principal_nip": "197001011999031001",
            },
        )

        self.academic_year = AcademicYear.objects.create(
            name="2025/2026",
            start_date="2025-07-01",
            end_date="2026-06-30",
            is_active=True,
        )
        self.school_class = SchoolClass.objects.create(name="Kelas 7", level_order=7)
        self.study_group = StudyGroup.objects.create(
            academic_year=self.academic_year,
            school_class=self.school_class,
            name="7A",
        )
        student_user = CustomUser.objects.create_user(
            username="backup-siswa",
            password="rahasia123",
            full_name="Siswa Backup",
            role=CustomUser.Role.STUDENT,
        )
        self.student = StudentProfile.objects.create(
            user=student_user,
            nis="7009",
            nisn="700900",
            gender=StudentProfile.Gender.MALE,
            class_name=self.study_group.name,
            study_group=self.study_group,
            entry_year=2025,
            is_active=True,
        )
        document_path = self.media_root / "student_documents" / "dokumen-scan.txt"
        document_path.parent.mkdir(parents=True, exist_ok=True)
        document_path.write_bytes(b"backup-content")
        self.document = StudentDocument.objects.create(
            student=self.student,
            document_type=StudentDocument.DocumentType.OTHER,
            title="Scan Dokumen",
            file="student_documents/dokumen-scan.txt",
        )

    def test_backup_download_contains_database_and_media(self):
        response = self.client.post(reverse("students:backup_restore"), {"action": "download"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/zip")

        archive = zipfile.ZipFile(BytesIO(response.content))
        members = set(archive.namelist())
        self.assertIn("data.json", members)
        self.assertIn("manifest.json", members)
        self.assertIn("media/student_documents/dokumen-scan.txt", members)

    def test_restore_roundtrip_rebuilds_database_and_media(self):
        download_response = self.client.post(reverse("students:backup_restore"), {"action": "download"})
        backup_file = SimpleUploadedFile(
            "pdm-backup.zip",
            download_response.content,
            content_type="application/zip",
        )

        restore_response = self.client.post(
            reverse("students:backup_restore"),
            {
                "action": "restore",
                "backup_file": backup_file,
                "confirm_restore": "on",
            },
        )

        self.assertEqual(restore_response.status_code, 302)
        self.assertEqual(StudentProfile.objects.count(), 1)
        self.assertEqual(StudentDocument.objects.count(), 1)
        restored_student = StudentProfile.objects.select_related("user").get(nis="7009")
        self.assertEqual(restored_student.user.full_name, "Siswa Backup")
        self.assertTrue((self.media_root / "student_documents" / "dokumen-scan.txt").exists())
