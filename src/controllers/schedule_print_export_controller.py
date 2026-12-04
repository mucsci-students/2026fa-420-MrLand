"""Generate directly downloadable PDFs for schedule print layouts."""

import re
from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import ClassVar

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from src.models.schedule_calendar_palette import COURSE_COLORS_LIGHT
from src.models.schedule_viewer_model import ScheduleEntry

ALL_GROUPS = "__all__"
PRINT_MEDIA_TYPE = "application/pdf"
DAY_ORDER = {"MON": 0, "TUE": 1, "WED": 2, "THU": 3, "FRI": 4}
MEETING_PATTERN = re.compile(r"^(MON|TUE|WED|THU|FRI) (\d{2}:\d{2})-(\d{2}:\d{2})(@online)?(\^)?$")

REPORTLAB_FONTS = Path(reportlab.__file__).parent / "fonts"
pdfmetrics.registerFont(TTFont("Vera", str(REPORTLAB_FONTS / "Vera.ttf")))
pdfmetrics.registerFont(TTFont("Vera-Bold", str(REPORTLAB_FONTS / "VeraBd.ttf")))


@dataclass(frozen=True)
class PrintableMeeting:
    course: str
    faculty: str
    resource_type: str
    resource_name: str
    day: str
    start: str
    end: str


class PrintLayoutTemplate(ABC):
    """Template method for building a schedule print layout."""

    orientation: str

    @abstractmethod
    def group(self, meetings: list[PrintableMeeting]) -> dict[str, list[PrintableMeeting]]:
        """Group meetings and return them in the intended section order."""

    @abstractmethod
    def label(self, key: str) -> str:
        """Return the heading for a group key."""

    @abstractmethod
    def columns(self) -> tuple[str, ...]:
        """Return the table headings for this grouping."""

    @abstractmethod
    def row_values(self, meeting: PrintableMeeting) -> tuple[str, ...]:
        """Return cell values for one meeting."""

    def build(
        self,
        entry: ScheduleEntry,
        meetings: list[PrintableMeeting],
        group_key: str,
    ) -> bytes:
        """Build a Monday-Friday calendar for each selected print group."""
        groups = self.group(meetings)
        if group_key == ALL_GROUPS:
            selected_groups = [
                (key, self._meetings_for_group(key, groups, meetings, entry.records))
                for key in groups
            ]
        elif group_key in groups:
            selected_groups = [
                (group_key, self._meetings_for_group(group_key, groups, meetings, entry.records))
            ]
        else:
            raise ValueError("Please choose a group available in the selected schedule.")

        course_colors = _course_color_map(meetings)
        buffer = BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=letter, pageCompression=1)
        pdf.setTitle(f"Print schedule - {entry.label}")

        if not selected_groups:
            _draw_empty_calendar(pdf, entry, self)
        else:
            for key, group_meetings in selected_groups:
                _draw_calendar_page(pdf, entry, self, key, group_meetings, course_colors)
                pdf.showPage()

        pdf.save()
        return buffer.getvalue()

    def _meetings_for_group(
        self,
        group_key: str,
        groups: dict[str, list[PrintableMeeting]],
        meetings: list[PrintableMeeting],
        _records: list[dict[str, str]],
    ) -> list[PrintableMeeting]:
        return groups[group_key]


class ResourcePrintLayoutTemplate(PrintLayoutTemplate):
    orientation = "Room and lab"
    _resource_order: ClassVar[dict[str, int]] = {
        "Room": 0,
        "Lab": 1,
        "Online": 2,
        "Unassigned": 3,
    }

    def group(self, meetings: list[PrintableMeeting]) -> dict[str, list[PrintableMeeting]]:
        groups: dict[str, list[PrintableMeeting]] = defaultdict(list)
        for meeting in meetings:
            groups[self._key(meeting)].append(meeting)
        return {
            key: groups[key]
            for key in sorted(
                groups,
                key=lambda group_key: (
                    self._resource_order[group_key.split(":", 1)[0]],
                    group_key.split(":", 1)[1].casefold(),
                ),
            )
        }

    def _meetings_for_group(
        self,
        group_key: str,
        groups: dict[str, list[PrintableMeeting]],
        meetings: list[PrintableMeeting],
        _records: list[dict[str, str]],
    ) -> list[PrintableMeeting]:
        """Include all meetings for courses assigned to a selected room or lab."""
        selected_resource = group_key.split(":", 1)[1]
        selected_courses = {
            record.get("course", "").strip()
            for record in _records
            if record.get("course", "").strip()
            and selected_resource in (record.get("room", "").strip(), record.get("lab", "").strip())
        }
        if not selected_courses:
            return groups[group_key]
        return [meeting for meeting in meetings if meeting.course in selected_courses]

    def columns(self) -> tuple[str, ...]:
        return "Course / section", "Faculty", "Day", "Start", "End"

    def label(self, key: str) -> str:
        resource_type, name = key.split(":", 1)
        return f"{resource_type}: {name}"

    def row_values(self, meeting: PrintableMeeting) -> tuple[str, ...]:
        return (
            meeting.course,
            meeting.faculty,
            meeting.day,
            _format_time_ampm(meeting.start),
            _format_time_ampm(meeting.end),
        )

    @staticmethod
    def _key(meeting: PrintableMeeting) -> str:
        return f"{meeting.resource_type}:{meeting.resource_name}"


class FacultyPrintLayoutTemplate(PrintLayoutTemplate):
    orientation = "Faculty"

    def group(self, meetings: list[PrintableMeeting]) -> dict[str, list[PrintableMeeting]]:
        groups: dict[str, list[PrintableMeeting]] = defaultdict(list)
        for meeting in meetings:
            groups[f"faculty:{meeting.faculty}"].append(meeting)
        return {key: groups[key] for key in sorted(groups, key=str.casefold)}

    def label(self, key: str) -> str:
        return key.removeprefix("faculty:")

    def columns(self) -> tuple[str, ...]:
        return "Course / section", "Room / lab", "Day", "Start", "End"

    def row_values(self, meeting: PrintableMeeting) -> tuple[str, ...]:
        resource = (
            meeting.resource_name
            if meeting.resource_type in {"Online", "Unassigned"}
            else f"{meeting.resource_type}: {meeting.resource_name}"
        )
        return (
            meeting.course,
            resource,
            meeting.day,
            _format_time_ampm(meeting.start),
            _format_time_ampm(meeting.end),
        )


PRINT_LAYOUT_TEMPLATES: dict[str, type[PrintLayoutTemplate]] = {
    "resource": ResourcePrintLayoutTemplate,
    "faculty": FacultyPrintLayoutTemplate,
}

DAYS = (
    ("MON", "Monday"),
    ("TUE", "Tuesday"),
    ("WED", "Wednesday"),
    ("THU", "Thursday"),
    ("FRI", "Friday"),
)


def _minutes(time_text: str) -> int:
    hour, minute = (int(part) for part in time_text.split(":"))
    return hour * 60 + minute


def _format_time_ampm(time_text: str) -> str:
    hour, minute = (int(part) for part in time_text.split(":"))
    normalized_hour = hour % 24
    return f"{normalized_hour % 12 or 12}:{minute:02d} {'AM' if normalized_hour < 12 else 'PM'}"


def _course_color_map(meetings: list[PrintableMeeting]) -> dict[str, str]:
    course_names = sorted({meeting.course for meeting in meetings})
    return {
        course: COURSE_COLORS_LIGHT[index % len(COURSE_COLORS_LIGHT)]
        for index, course in enumerate(course_names)
    }


def _draw_wrapped_text(
    pdf: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    width: float,
    line_height: float,
    max_lines: int,
    font_name: str = "Vera",
    font_size: float = 7,
) -> tuple[list[str], bool]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if pdf.stringWidth(candidate, font_name, font_size) <= width:
            current = candidate
        else:
            if current:
                lines.append(current)
                current = ""
            if pdf.stringWidth(word, font_name, font_size) <= width:
                current = word
                continue

            pieces: list[str] = []
            piece = ""
            for character in word:
                candidate_piece = f"{piece}{character}"
                if pdf.stringWidth(candidate_piece, font_name, font_size) <= width:
                    piece = candidate_piece
                else:
                    if piece:
                        pieces.append(piece)
                    piece = character
            if piece:
                pieces.append(piece)
            lines.extend(pieces[:-1])
            current = pieces[-1] if pieces else ""
    if current:
        lines.append(current)

    overflow = len(lines) > max_lines
    for line in lines[:max_lines]:
        pdf.drawString(x, y, line)
        y -= line_height
    return lines[max_lines:], overflow


def _meeting_lanes(meetings: list[PrintableMeeting]) -> dict[int, tuple[int, int]]:
    """Return each meeting's lane and lane count among overlapping meetings that day."""
    by_day: dict[str, list[tuple[int, int, int]]] = defaultdict(list)
    for index, meeting in enumerate(meetings):
        start = _minutes(meeting.start)
        end = _minutes(meeting.end)
        if end > start:
            by_day[meeting.day].append((start, end, index))

    lanes: dict[int, tuple[int, int]] = {}
    for intervals in by_day.values():
        intervals.sort()
        component: list[tuple[int, int, int]] = []
        component_end = -1

        def assign_component(
            component_intervals: list[tuple[int, int, int]],
        ) -> None:
            lane_ends: list[int] = []
            assignments: list[tuple[int, int]] = []
            for start, end, index in component_intervals:
                lane = next(
                    (lane for lane, lane_end in enumerate(lane_ends) if lane_end <= start),
                    len(lane_ends),
                )
                if lane == len(lane_ends):
                    lane_ends.append(end)
                else:
                    lane_ends[lane] = end
                assignments.append((index, lane))
            lane_count = len(lane_ends)
            for index, lane in assignments:
                lanes[index] = (lane, lane_count)

        for interval in intervals:
            start, end, _ = interval
            if component and start >= component_end:
                assign_component(component)
                component = []
            component.append(interval)
            component_end = max(component_end, end)
        if component:
            assign_component(component)

    return lanes


def _draw_calendar_page(
    pdf: canvas.Canvas,
    entry: ScheduleEntry,
    template: PrintLayoutTemplate,
    key: str,
    meetings: list[PrintableMeeting],
    course_colors: dict[str, str],
) -> None:
    page_width, page_height = letter
    margin = 0.45 * inch
    top = page_height - margin
    left = margin

    pdf.setFillColor(colors.HexColor("#ffffff"))
    pdf.rect(0, 0, page_width, page_height, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#111827"))
    pdf.setFont("Vera-Bold", 16)
    pdf.drawString(left, top - 18, f"Schedule - {template.orientation} calendar")
    pdf.setFont("Vera", 8)
    pdf.drawString(left, top - 34, f"Schedule: {entry.label}")
    pdf.setFont("Vera-Bold", 11)
    pdf.drawString(left, top - 52, f"{template.orientation} - {template.label(key)}")

    grid_top = top - 72
    grid_bottom = margin + 18
    time_width = 0.48 * inch
    grid_width = page_width - 2 * margin - time_width
    day_width = grid_width / 5
    grid_height = grid_top - grid_bottom

    pdf.setFillColor(colors.HexColor("#dbeafe"))
    pdf.rect(left + time_width, grid_top - 24, grid_width, 24, fill=1, stroke=0)
    pdf.setFillColor(colors.HexColor("#1f2937"))
    pdf.setFont("Vera-Bold", 9)
    for index, (day_code, day_name) in enumerate(DAYS):
        x = left + time_width + index * day_width
        pdf.drawCentredString(x + day_width / 2, grid_top - 16, day_name)

    valid_meetings = [
        meeting for meeting in meetings if _minutes(meeting.end) > _minutes(meeting.start)
    ]
    earliest = min(
        (_minutes(meeting.start) for meeting in valid_meetings),
        default=8 * 60,
    )
    latest = max(
        (_minutes(meeting.end) for meeting in valid_meetings),
        default=18 * 60,
    )

    start_minute = (earliest // 60) * 60
    end_minute = ((latest + 59) // 60) * 60
    if not valid_meetings:
        start_minute, end_minute = 8 * 60, 18 * 60

    if end_minute <= start_minute:
        end_minute = start_minute + 60

    for hour in range(start_minute // 60, end_minute // 60):
        minute = hour * 60
        y = (
            grid_top
            - 24
            - ((minute - start_minute) / (end_minute - start_minute)) * (grid_height - 24)
        )
        pdf.setStrokeColor(colors.HexColor("#cbd5e1"))
        pdf.setLineWidth(0.45)
        pdf.line(left + time_width, y, left + time_width + grid_width, y)
        if minute <= end_minute:
            pdf.setFillColor(colors.HexColor("#64748b"))
            pdf.setFont("Vera", 7)
            hour_label = f"{hour % 12 or 12}:00 {'AM' if hour % 24 < 12 else 'PM'}"
            pdf.drawRightString(left + time_width - 4, y - 3, hour_label)

    pdf.setStrokeColor(colors.HexColor("#94a3b8"))
    pdf.setLineWidth(0.7)
    pdf.rect(left + time_width, grid_bottom, grid_width, grid_height - 24, fill=0, stroke=1)
    for index in range(6):
        x = left + time_width + index * day_width
        pdf.line(x, grid_top - 24, x, grid_bottom)

    usable_top = grid_top - 24
    usable_height = grid_height - 24
    meeting_lanes = _meeting_lanes(meetings)
    for meeting_index, meeting in enumerate(meetings):
        day_index = DAY_ORDER[meeting.day]
        meeting_start_value = _minutes(meeting.start)
        meeting_end_value = _minutes(meeting.end)
        if meeting_end_value <= meeting_start_value:
            continue
        meeting_start = max(meeting_start_value, start_minute)
        meeting_end = min(meeting_end_value, end_minute)
        y_top = (
            usable_top
            - ((meeting_start - start_minute) / (end_minute - start_minute)) * usable_height
        )
        y_bottom = (
            usable_top
            - ((meeting_end - start_minute) / (end_minute - start_minute)) * usable_height
        )
        card_height = max(y_top - y_bottom - 2, 10)
        card_y = y_bottom + 1
        lane, lane_count = meeting_lanes.get(meeting_index, (0, 1))
        lane_gap = 2
        card_width = (day_width - 6 - lane_gap * (lane_count - 1)) / lane_count
        card_x = left + time_width + day_index * day_width + 3 + lane * (card_width + lane_gap)
        pdf.setFillColor(colors.HexColor(course_colors[meeting.course]))
        pdf.setStrokeColor(colors.HexColor("#64748b"))
        pdf.roundRect(card_x, card_y, card_width, card_height, 3, fill=1, stroke=1)
        pdf.setFillColor(colors.HexColor("#172554"))
        pdf.setFont("Vera-Bold", 7)
        text_y = card_y + card_height - 9
        course_overflow, _ = _draw_wrapped_text(
            pdf,
            meeting.course,
            card_x + 4,
            text_y,
            card_width - 8,
            8,
            2,
            font_name="Vera-Bold",
            font_size=7,
        )
        pdf.setFont("Vera", 6)
        time_detail = f"{_format_time_ampm(meeting.start)}-{_format_time_ampm(meeting.end)}"
        resource = meeting.resource_name
        detail = time_detail
        if template.orientation == "Faculty":
            detail += f" | {resource}"
        else:
            detail += f" | {resource} | {meeting.faculty}"

        detail_start_y = card_y + card_height - 24
        detail_space = max(detail_start_y - card_y - 4, 0)
        detail_max_lines = max(1, int(detail_space // 7))
        detail_overflow = False

        if template.orientation == "Faculty" and resource:
            if pdf.stringWidth(f"{time_detail} | {resource}", "Vera", 6) > card_width - 8:
                _, time_overflow = _draw_wrapped_text(
                    pdf,
                    time_detail,
                    card_x + 4,
                    detail_start_y,
                    card_width - 8,
                    7,
                    detail_max_lines,
                    font_name="Vera",
                    font_size=6,
                )
                detail_overflow = time_overflow
                if detail_max_lines > 1:
                    _, resource_overflow = _draw_wrapped_text(
                        pdf,
                        resource,
                        card_x + 4,
                        detail_start_y - 7,
                        card_width - 8,
                        7,
                        detail_max_lines - 1,
                        font_name="Vera",
                        font_size=6,
                    )
                    detail_overflow = detail_overflow or resource_overflow
                else:
                    detail_overflow = True
            else:
                _, detail_overflow = _draw_wrapped_text(
                    pdf,
                    detail,
                    card_x + 4,
                    detail_start_y,
                    card_width - 8,
                    7,
                    detail_max_lines,
                    font_name="Vera",
                    font_size=6,
                )
        else:
            _, detail_overflow = _draw_wrapped_text(
                pdf,
                detail,
                card_x + 4,
                detail_start_y,
                card_width - 8,
                7,
                detail_max_lines,
                font_name="Vera",
                font_size=6,
            )
        if course_overflow or detail_overflow:
            pdf.setFillColor(colors.HexColor("#991b1b"))
            pdf.setFont("Vera-Bold", 5)
            if card_height >= 20:
                pdf.drawRightString(card_x + card_width - 4, card_y + 3, "…")


def _draw_empty_calendar(
    pdf: canvas.Canvas, entry: ScheduleEntry, template: PrintLayoutTemplate
) -> None:
    page_width, page_height = letter
    pdf.setFillColor(colors.HexColor("#111827"))
    pdf.setFont("Vera-Bold", 16)
    pdf.drawString(
        0.55 * inch, page_height - 0.75 * inch, f"Schedule - {template.orientation} calendar"
    )
    pdf.setFont("Vera", 9)
    pdf.drawString(0.55 * inch, page_height - 1.05 * inch, f"Schedule: {entry.label}")
    pdf.setStrokeColor(colors.HexColor("#777777"))
    pdf.roundRect(
        0.55 * inch,
        page_height - 2.0 * inch,
        page_width - 1.1 * inch,
        0.65 * inch,
        4,
        fill=0,
        stroke=1,
    )
    pdf.drawString(
        0.75 * inch, page_height - 1.66 * inch, "No meetings are available in this schedule."
    )


def print_group_options(entry: ScheduleEntry | None, orientation: str) -> dict[str, str]:
    """Return selectable groups for a schedule and print orientation."""
    template = _layout_template(orientation)
    if entry is None:
        return {ALL_GROUPS: "All groups"}
    groups = template.group(_parse_meetings(entry.records))
    all_label = (
        "All rooms, labs, and online/unassigned meetings"
        if orientation == "resource"
        else "All faculty"
    )
    return {ALL_GROUPS: all_label, **{key: template.label(key) for key in groups}}


def export_print_schedule(
    entry: ScheduleEntry | None,
    orientation: str,
    group_key: str,
) -> tuple[tuple[bytes, str, str] | None, str | None]:
    """Return a PDF schedule to download, or a user-readable error."""
    if entry is None:
        return None, "There is no schedule to export."
    try:
        template = _layout_template(orientation)
        meetings = _parse_meetings(entry.records)
        content = template.build(entry, meetings, group_key)
        base_name = _safe_name(Path(entry.file_name).stem if entry.file_name else entry.config_name)
        grouping = "rooms_labs" if orientation == "resource" else "faculty"
        suffix = "" if group_key == ALL_GROUPS else f"_{_safe_name(template.label(group_key))}"
        file_name = f"{base_name}_{grouping}{suffix}.pdf"
    except ValueError as error:
        return None, f"Could not prepare the PDF: {error}"
    return (content, file_name, PRINT_MEDIA_TYPE), None


def _layout_template(orientation: str) -> PrintLayoutTemplate:
    try:
        return PRINT_LAYOUT_TEMPLATES[orientation]()
    except KeyError as error:
        raise ValueError("Choose room/lab or faculty grouping.") from error


def _parse_meetings(records: list[dict[str, str]]) -> list[PrintableMeeting]:
    meetings = []
    for record in records:
        for raw_meeting in record.get("times", "").split(","):
            raw_meeting = raw_meeting.strip()
            if not raw_meeting:
                continue
            match = MEETING_PATTERN.fullmatch(raw_meeting)
            if match is None:
                raise ValueError(f"Unrecognized meeting time '{raw_meeting}'.")
            day, start, end, online_marker, lab_marker = match.groups()
            if online_marker:
                resource_type, resource_name = "Online", "Online"
            elif lab_marker and record.get("lab", "").strip():
                resource_type, resource_name = "Lab", record["lab"].strip()
            elif not lab_marker and record.get("room", "").strip():
                resource_type, resource_name = "Room", record["room"].strip()
            else:
                resource_type, resource_name = "Unassigned", "Unassigned"
            meetings.append(
                PrintableMeeting(
                    course=record.get("course", "").strip(),
                    faculty=record.get("faculty", "").strip() or "Unassigned",
                    resource_type=resource_type,
                    resource_name=resource_name,
                    day=day,
                    start=start,
                    end=end,
                )
            )
    return meetings


def _safe_name(text: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text or "").strip(" .")
    return cleaned.replace(" ", "_") or "schedule"
