import io

import pytest
from pypdf import PdfReader

from src.controllers.schedule_print_export_controller import (
    ALL_GROUPS,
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
    assert "09:00-09:50" in layout
    assert "10:00-10:50" in layout
    assert "<schedule>" in layout
    assert float(reader.pages[0].mediabox.width) == 612
    assert float(reader.pages[0].mediabox.height) == 792


def test_faculty_layout_identifies_resources_and_nonphysical_meetings(schedule_entry):
    group = "faculty:Dr. Smith"
    export, error = export_print_schedule(schedule_entry, "faculty", group)

    assert error is None
    assert export is not None
    layout = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(export[0])).pages)
    assert "Faculty - Dr. Smith" in layout
    assert "Room:" in layout
    assert "Room 101" in layout
    assert "Lab: Lab A" in layout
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
    assert "09:00-09:01" in layout


def test_calendar_defaults_to_8am_to_6pm():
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
    assert "8:00 AM" in layout
    assert "6:00 PM" in layout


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
    assert "8:00 PM" in layout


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
