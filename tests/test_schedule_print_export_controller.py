import io

import pytest
from pypdf import PdfReader

from src.controllers.schedule_print_export_controller import (
    ALL_GROUPS,
    PrintableMeeting,
    _course_color_map,
    _draw_wrapped_text,
    _meeting_lanes,
    export_print_schedule,
    print_group_options,
)
from src.models.schedule_viewer_model import ScheduleEntry


@pytest.fixture
def schedule_entry():
    return ScheduleEntry(
        label="Fall <schedule> (generated)",
        config_name="Fall schedule",
        source="generated",
        records=[
            {
                "course": "CMSC 420-01",
                "faculty": "Dr. Smith",
                "room": "Room 101",
                "lab": "Lab A",
                "times": "TUE 10:00-10:50,MON 09:00-09:50,TUE 11:00-11:50^",
            },
            {
                "course": "CMSC 430-02",
                "faculty": "Dr. Jones",
                "room": "",
                "lab": "",
                "times": "WED 13:00-13:50@online",
            },
        ],
    )


def test_resource_print_groups_include_rooms_labs_and_online(schedule_entry):
    options = print_group_options(schedule_entry, "resource")

    assert list(options.values()) == [
        "All rooms, labs, and online/unassigned meetings",
        "Room: Room 101",
        "Lab: Lab A",
        "Online: Online",
    ]


def test_resource_layout_sorts_meetings_and_identifies_sections(schedule_entry):
    group = "Room:Room 101"
    export, error = export_print_schedule(schedule_entry, "resource", group)

    assert error is None
    assert export is not None
    content, file_name, media_type = export
    assert file_name == "Fall_schedule_rooms_labs_Room__Room_101.pdf"
    assert media_type == "application/pdf"
    assert content.startswith(b"%PDF-")
    reader = PdfReader(io.BytesIO(content))
    layout = "\n".join(page.extract_text() for page in reader.pages)
    assert "Schedule - Room and lab calendar" in layout
    assert "Room and lab - Room: Room 101" in layout
    assert "Monday" in layout
    assert "Tuesday" in layout
    assert "Wednesday" in layout
    assert "Thursday" in layout
    assert "Friday" in layout
    assert "CMSC 420-01" in layout
    assert "Dr. Smith" in layout
    assert "Room 101" in layout
    assert "Lab A" in layout
    assert "9:00 AM-9:50 AM" in layout
    assert "10:00 AM-10:50 AM" in layout
    assert "<schedule>" in layout
    assert float(reader.pages[0].mediabox.width) == 612
    assert float(reader.pages[0].mediabox.height) == 792


def test_resource_exports_include_all_meetings_for_each_courses_resources():
    entry = ScheduleEntry(
        label="Resource course meetings",
        config_name="resource_course_meetings",
        source="generated",
        records=[
            {
                "course": "CMSC 140.01",
                "faculty": "Hardy",
                "room": "Roddy 136",
                "lab": "Linux",
                "times": "MON 09:00-09:50,TUE 11:00-11:50^,WED 13:00-13:50",
            },
            {
                "course": "CMSC 140.02",
                "faculty": "Hardy",
                "room": "Roddy 136",
                "lab": "Linux",
                "times": "MON 10:00-10:50,TUE 12:00-12:50^,WED 14:00-14:50",
            },
            {
                "course": "CMSC 155.01",
                "faculty": "Hardy",
                "room": "Roddy 136",
                "lab": "Linux",
                "times": "THU 15:00-15:50^",
            },
            {
                "course": "CMSC 152.01",
                "faculty": "Hardy",
                "room": "Roddy 147",
                "lab": "Mac",
                "times": "MON 15:00-15:50,TUE 16:00-16:50^",
            },
        ],
    )

    expected_times = (
        "9:00 AM-9:50 AM",
        "11:00 AM-11:50 AM",
        "1:00 PM-1:50 PM",
        "10:00 AM-10:50 AM",
        "12:00 PM-12:50 PM",
        "2:00 PM-2:50 PM",
        "3:00 PM-3:50 PM",
    )
    for group in ("Room:Roddy 136", "Lab:Linux"):
        export, error = export_print_schedule(entry, "resource", group)

        assert error is None
        assert export is not None
        layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
        assert "CMSC 140.01" in layout
        assert "CMSC 140.02" in layout
        assert "CMSC 155.01" in layout
        assert "CMSC 152.01" not in layout
        assert "Linux" in layout
        for expected_time in expected_times:
            assert expected_time in layout

    export, error = export_print_schedule(entry, "resource", ALL_GROUPS)

    assert error is None
    assert export is not None
    pages = [page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages]
    assert len(pages) == 4
    expected_page_courses = {
        "Room and lab - Room: Roddy 136": {
            "CMSC 140.01",
            "CMSC 140.02",
            "CMSC 155.01",
        },
        "Room and lab - Room: Roddy 147": {"CMSC 152.01"},
        "Room and lab - Lab: Linux": {
            "CMSC 140.01",
            "CMSC 140.02",
            "CMSC 155.01",
        },
        "Room and lab - Lab: Mac": {"CMSC 152.01"},
    }
    for heading, expected_courses in expected_page_courses.items():
        page = next(page for page in pages if heading in page)
        actual_courses = {
            course
            for course in ("CMSC 140.01", "CMSC 140.02", "CMSC 155.01", "CMSC 152.01")
            if course in page
        }
        assert actual_courses == expected_courses

    for heading in (
        "Room and lab - Room: Roddy 136",
        "Room and lab - Lab: Linux",
    ):
        page = next(page for page in pages if heading in page)
        for expected_time in expected_times:
            assert expected_time in page


def test_selected_room_and_lab_exports_expand_courses_like_the_viewer():
    entry = ScheduleEntry(
        label="Other resource course meetings",
        config_name="other_resource_course_meetings",
        source="generated",
        records=[
            {
                "course": "CMSC 152.01",
                "faculty": "Hardy",
                "room": "Roddy 147",
                "lab": "Mac",
                "times": "MON 09:00-09:50,TUE 11:00-11:50^",
            },
            {
                "course": "CMSC 160.01",
                "faculty": "Hardy",
                "room": "Mac",
                "lab": "Audio",
                "times": "WED 13:00-13:50,THU 15:00-15:50^",
            },
        ],
    )

    expected_courses = {
        "Room:Roddy 147": {"CMSC 152.01"},
        "Lab:Mac": {"CMSC 152.01", "CMSC 160.01"},
        "Room:Mac": {"CMSC 152.01", "CMSC 160.01"},
        "Lab:Audio": {"CMSC 160.01"},
    }
    for group, included_courses in expected_courses.items():
        export, error = export_print_schedule(entry, "resource", group)

        assert error is None
        assert export is not None
        layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
        actual_courses = {course for course in ("CMSC 152.01", "CMSC 160.01") if course in layout}
        assert actual_courses == included_courses


def test_faculty_layout_identifies_resources_and_nonphysical_meetings(schedule_entry):
    group = "faculty:Dr. Smith"
    export, error = export_print_schedule(schedule_entry, "faculty", group)

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "Faculty - Dr. Smith" in layout
    assert "Room 101" in layout
    assert "Lab A" in layout
    assert "Lab: Lab A" not in layout
    assert "CMSC 430-02" not in layout

    online_export, online_error = export_print_schedule(
        schedule_entry, "faculty", "faculty:Dr. Jones"
    )
    assert online_error is None
    assert online_export is not None
    online_layout = "\n".join(
        page.extract_text() for page in PdfReader(io.BytesIO(online_export[0])).pages
    )
    assert "Online" in online_layout


def test_long_faculty_resource_marks_detail_overflow():
    entry = ScheduleEntry(
        label="Overflow schedule",
        config_name="overflow",
        source="generated",
        records=[
            {
                "course": "CMSC 500-01",
                "faculty": "Dr. Long Name",
                "room": "A room name that does not fit in a single-line meeting card",
                "lab": "",
                "times": "MON 09:00-09:01",
            }
        ],
    )

    export, error = export_print_schedule(entry, "faculty", "faculty:Dr. Long Name")

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "9:00 AM-9:01 AM" in layout


def test_calendar_matches_viewer_hours_for_the_selected_meetings():
    entry = ScheduleEntry(
        label="Default hours",
        config_name="default_hours",
        source="generated",
        records=[
            {
                "course": "CMSC 100-01",
                "faculty": "Dr. Smith",
                "room": "Room 100",
                "lab": "",
                "times": "MON 09:00-09:50",
            }
        ],
    )

    export, error = export_print_schedule(entry, "resource", "Room:Room 100")

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "9:00 AM" in layout
    assert "8:00 AM" not in layout
    assert "6:00 PM" not in layout


def test_calendar_expands_to_meetings_before_8am_and_after_6pm():
    entry = ScheduleEntry(
        label="Extended hours",
        config_name="extended_hours",
        source="generated",
        records=[
            {
                "course": "CMSC 101-01",
                "faculty": "Dr. Early",
                "room": "Room 101",
                "lab": "",
                "times": "MON 07:15-08:05",
            },
            {
                "course": "CMSC 102-01",
                "faculty": "Dr. Late",
                "room": "Room 102",
                "lab": "",
                "times": "TUE 18:30-20:00",
            },
        ],
    )

    export, error = export_print_schedule(entry, "resource", ALL_GROUPS)

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "7:00 AM" in layout
    assert "7:00 PM" in layout
    assert "8:00 PM" in layout


def test_calendar_formats_meeting_times_with_am_and_pm():
    entry = ScheduleEntry(
        label="Midnight endpoint",
        config_name="midnight",
        source="generated",
        records=[
            {
                "course": "CMSC 101-01",
                "faculty": "Dr. Smith",
                "room": "Room 101",
                "lab": "",
                "times": "MON 23:00-24:00",
            },
            {
                "course": "CMSC 102-01",
                "faculty": "Dr. Jones",
                "room": "Room 101",
                "lab": "",
                "times": "TUE 12:00-13:00",
            },
        ],
    )

    export, error = export_print_schedule(entry, "resource", "Room:Room 101")

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "12:00 PM" in layout
    assert "12:00 AM" in layout
    assert "11:00 PM-12:00 AM" in layout
    assert "12:00 PM-1:00 PM" in layout


def test_oversized_words_are_split_to_fit_the_text_width():
    from reportlab.pdfgen.canvas import Canvas

    class RecordingCanvas(Canvas):
        def __init__(self):
            super().__init__(io.BytesIO())
            self.drawn: list[str] = []

        def drawString(self, x, y, text, *args, **kwargs):
            self.drawn.append(text)

    pdf = RecordingCanvas()
    width = pdf.stringWidth("W" * 20, "Vera", 7)
    remainder, overflow = _draw_wrapped_text(
        pdf, "W" * 100, 0, 0, width, 8, 2, font_name="Vera", font_size=7
    )

    assert len(pdf.drawn) == 2
    assert all(pdf.stringWidth(line, "Vera", 7) <= width for line in pdf.drawn)
    assert overflow
    assert remainder

    normal_pdf = RecordingCanvas()
    normal_width = normal_pdf.stringWidth("Room", "Vera", 7)
    _draw_wrapped_text(
        normal_pdf, "Room 101", 0, 0, normal_width, 8, 2, font_name="Vera", font_size=7
    )
    assert normal_pdf.drawn == ["Room", "101"]


def test_overlapping_meetings_use_separate_lanes_in_the_same_day():
    meetings = [
        PrintableMeeting("CMSC 100-01", "Dr. Smith", "Online", "Online", "MON", "09:00", "10:00"),
        PrintableMeeting("CMSC 200-01", "Dr. Jones", "Online", "Online", "MON", "09:30", "10:30"),
        PrintableMeeting("CMSC 300-01", "Dr. Lee", "Online", "Online", "MON", "10:30", "11:30"),
    ]

    lanes = _meeting_lanes(meetings)

    assert lanes == {0: (0, 2), 1: (1, 2), 2: (0, 1)}

    entry = ScheduleEntry(
        label="Online overlap",
        config_name="online_overlap",
        source="generated",
        records=[
            {
                "course": "ALPHA",
                "faculty": "Dr. Smith",
                "room": "",
                "lab": "",
                "times": "MON 09:00-10:00@online",
            },
            {
                "course": "BRAVO",
                "faculty": "Dr. Jones",
                "room": "",
                "lab": "",
                "times": "MON 09:30-10:30@online",
            },
        ],
    )
    export, error = export_print_schedule(entry, "resource", "Online:Online")

    assert error is None
    assert export is not None
    course_positions = {}

    def collect_course_positions(*args):
        text = args[0]
        for course in ("ALPHA", "BRAVO"):
            if course in text:
                course_positions[course] = args[2][4]

    reader = PdfReader(io.BytesIO(export[0]))
    reader.pages[0].extract_text(visitor_text=collect_course_positions)
    assert set(course_positions) == {"ALPHA", "BRAVO"}
    assert course_positions["ALPHA"] != course_positions["BRAVO"]


def test_pdf_course_colors_match_by_name_and_use_viewer_palette():
    meetings = [
        PrintableMeeting(
            f"CS{course_number:03}",
            "Dr. Smith",
            "Room",
            "101",
            "MON",
            "09:00",
            "10:00",
        )
        for course_number in range(100, 113)
    ]
    meetings.append(PrintableMeeting("CS100", "Dr. Smith", "Room", "101", "TUE", "09:00", "10:00"))

    course_colors = _course_color_map(meetings)

    assert course_colors["CS100"] == "#d4e8ed"
    assert course_colors["CS101"] == "#e4dcf5"
    assert len(course_colors) == 13
    assert course_colors["CS112"] == course_colors["CS100"]


def test_empty_schedule_returns_labeled_print_layout():
    entry = ScheduleEntry(
        label="Empty schedule",
        config_name="empty",
        source="file",
        records=[],
    )

    export, error = export_print_schedule(entry, "resource", ALL_GROUPS)

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "No meetings are available in this schedule." in layout


def test_export_rejects_missing_group_and_malformed_meeting(schedule_entry):
    missing, missing_error = export_print_schedule(schedule_entry, "resource", "Room:missing")
    assert missing is None
    assert missing_error == (
        "Could not prepare the PDF: Please choose a group available in the selected schedule."
    )

    schedule_entry.records[0]["times"] = "not-a-meeting"
    export, error = export_print_schedule(schedule_entry, "faculty", ALL_GROUPS)
    assert export is None
    assert error == "Could not prepare the PDF: Unrecognized meeting time 'not-a-meeting'."
