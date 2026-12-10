"""
Live contract tests against the real StudiePlus API.

Goal: detect when StudiePlus changes their GWT structure. We assert on
SHAPE (types, regex, sanity) — not values — because the data changes all
the time.

Tests also print the current schedule, assignments, and notes/files for
one lesson, so you can quickly compare against the browser.

Run with:
    pytest tests/test_live.py

Skips automatically if credentials are missing in .env.
"""
from collections import defaultdict
from datetime import datetime, timedelta

from conftest import (
    SUB,
    assert_assignment_shape,
    assert_file_shape,
    assert_lesson_shape,
    banner,
    fmt_flags,
    looks_like_gwt_leak,
)


async def test_schedule_this_week(scraper):
    lessons, week_number, year, dates = await scraper.parse_schedule(week_offset=0)

    assert week_number.isdigit() and 1 <= int(week_number) <= 53
    assert year.isdigit() and len(year) == 4
    assert isinstance(lessons, list)
    assert lessons, "Got 0 lessons — is it a holiday, or is something broken?"

    for lesson in lessons:
        assert_lesson_shape(lesson)

    banner(f"SCHEDULE — Week {week_number}/{year}")
    by_date = defaultdict(list)
    for l in lessons:
        by_date[l["date"]].append(l)

    for date in sorted(by_date):
        day_lessons = sorted(by_date[date], key=lambda x: x["time"])
        weekday = day_lessons[0]["weekday"]
        print(f"\n{weekday} {date}")
        for l in day_lessons:
            print(
                f"  {l['time']:13} "
                f"{l['subject']:25} "
                f"{l['teacher']:25} "
                f"{l['room']:10} "
                f"{fmt_flags(l)}"
            )
    print(f"\nTotal: {len(lessons)} lessons")


async def test_assignments(scraper):
    open_assignments = await scraper.get_homework(only_open=True)
    all_assignments = await scraper.get_homework(only_open=False)

    assert isinstance(open_assignments, list)
    assert isinstance(all_assignments, list)
    assert len(all_assignments) >= len(open_assignments)

    for a in all_assignments:
        assert_assignment_shape(a)

    banner(f"ASSIGNMENTS — {len(open_assignments)} open, "
           f"{len(all_assignments)} total")
    for i, a in enumerate(open_assignments, 1):
        status = "submitted" if a["submitted"] else "not submitted"
        print(f"\n[{i}] {a['subject']} — {a['title']}")
        print(f"    Deadline: {a['deadline'] or '(none)'}")
        print(f"    Class:    {a['class']}")
        print(f"    Week:     {a['week']}")
        print(f"    Status:   {status}")
        print(f"    Time:     {a['student_time']}/{a['subject_budget_hours']} hours")


async def test_lesson_note_and_files(scraper):
    """Find a lesson where the file-fetching chain actually returns files,
    and print the note + files for it.

    Note: the schedule's `has_files` flag is set heuristically and produces
    false positives (lessons with `has_files=True` but no real files). We
    iterate until we find a lesson where `get_lesson_files_with_urls`
    actually returns something, so the test verifies the full chain.
    """
    target = None
    files = []
    for offset in (0, -1, 1, -2, 2):
        candidates, *_ = await scraper.parse_schedule(week_offset=offset)
        for lesson in candidates:
            if not lesson["has_files"]:
                continue
            fetched = scraper.get_lesson_files_with_urls(lesson["lesson_id"])
            if fetched:
                target = lesson
                files = fetched
                break
        if target:
            break

    if target is None:
        import pytest
        pytest.skip(
            "No lesson with actual fetchable files found within ±2 weeks "
            "(has_files=True is heuristic and may not match real attachments)"
        )

    assert_lesson_shape(target)
    for f in files:
        assert_file_shape(f)

    banner(
        f"LESSON — {target['subject']} "
        f"({target['weekday']} {target['date']} {target['time']})"
    )
    print(f"Teacher: {target['teacher']}")
    print(f"Room:    {target['room']}")
    print(f"ID:      {target['lesson_id']}")

    if target["homework"]:
        print(f"\n{SUB}\nHomework ({len(target['homework'])} chars):\n{SUB}")
        print(target["homework"])

    if target["note"]:
        print(f"\n{SUB}\nNote ({len(target['note'])} chars):\n{SUB}")
        print(target["note"])

    print(f"\n{SUB}\nFiles ({len(files)}):\n{SUB}")
    for f in files:
        print(f"  - {f['name']}")
        if f.get("url"):
            print(f"    {f['url']}")
        else:
            print(f"    (no URL — id={f['id']})")


async def test_schedule_range_parses_strictly(scraper):
    """Six weeks (1 back, 4 ahead) fetched in one call must parse strictly: an
    unregistered GWT type in any of those weeks would otherwise silently drop
    or garble lessons."""
    today = datetime.now()
    monday = datetime(today.year, today.month, today.day) - timedelta(days=today.weekday())
    start = monday - timedelta(weeks=1)
    end = monday + timedelta(weeks=5) - timedelta(days=1)
    lessons = scraper.get_lessons_in_range(start, end)

    assert lessons, "Got 0 lessons for a 6-week window — is something broken?"
    for lesson in lessons:
        assert lesson.start_time, f"Lesson without start time: {lesson!r}"
        assert start <= lesson.start_time < end + timedelta(days=1)
        for text in (lesson.subject, lesson.note, lesson.homework, *lesson.rooms, *lesson.teachers):
            assert not looks_like_gwt_leak(text), \
                f"{text!r} looks like a GWT internal — parser misaligned?"

    banner(f"SCHEDULE RANGE — {start:%d.%m} to {end:%d.%m.%Y}")
    by_week = defaultdict(int)
    for l in lessons:
        by_week[l.start_time.isocalendar()[1]] += 1
    for week in sorted(by_week):
        print(f"  Week {week}: {by_week[week]} lessons")


async def test_assignments_parse_strictly(scraper):
    """The strict fetch used by the calendar feed must agree with get_homework."""
    strict_all = scraper.get_assignments(only_open=False)
    lenient_all = await scraper.get_homework(only_open=False)

    assert len(strict_all) == len(lenient_all)
    for a in strict_all:
        assert_assignment_shape(a)


async def test_assignment_files_have_download_urls(scraper):
    """Files on an assignment must come with a signed URL that actually serves
    the file — without it the MCP has nothing to download from."""
    open_assignments = await scraper.get_homework(only_open=True)
    all_assignments = await scraper.get_homework(only_open=False)
    candidates = [a for a in open_assignments + all_assignments if a.get("teacher_file_container_id")]

    target = None
    for a in candidates[:10]:
        details = await scraper.get_assignment_details(a["id"])
        if details.get("files"):
            target = details
            break

    if target is None:
        import pytest
        pytest.skip("No assignment with files among the first 10 with a teacher file container")

    for f in target["files"]:
        assert_file_shape(f)
        assert f.get("url"), f"Assignment file without URL: {f!r}"
        response = scraper.session.get(f["url"], stream=True, timeout=(10, 30))
        response.close()
        assert response.status_code == 200, f"Signed URL returned HTTP {response.status_code}"

    banner(f"ASSIGNMENT FILES — {target['subject']} — {target['assignment_title']}")
    for f in target["files"]:
        print(f"  - [{f['source']}] {f['name']}")


async def test_graded_assignment_has_feedback(scraper):
    """A graded assignment must carry its grade or written feedback, and the
    teacher's corrected files must come back as source 'feedback'. A shifted
    AfleveringBedoemmelse would put the aflevering id or a date in these fields."""
    all_assignments = scraper.get_assignments(only_open=False)
    graded = [a for a in all_assignments if a["graded_at"]]
    if not graded:
        import pytest
        pytest.skip("No graded assignments")

    for a in graded:
        assert a["status"], f"Unknown status on {a['title']!r}"
        assert len(a["grade"]) < 20, f"Grade is too long to be a grade: {a['grade']!r:.100}"
        assert not looks_like_gwt_leak(a["feedback"]), f"Feedback looks like GWT data: {a['feedback']!r:.100}"

    with_files = [a for a in graded if a["feedback_file_container_id"]]
    target = None
    for a in with_files[:10]:
        details = await scraper.get_assignment_details(a["id"])
        if any(f["source"] == "feedback" for f in details["files"]):
            target = details
            break

    banner("GRADED ASSIGNMENTS")
    for a in graded[:5]:
        print(f"  - {a['subject']} — {a['title']}: {a['grade']!r} — {a['feedback'][:60]!r}")
    if target:
        print(f"  Feedback files on {target['assignment_title']}:")
        for f in target["files"]:
            if f["source"] == "feedback":
                assert_file_shape(f)
                print(f"    - {f['name']}")


async def test_expired_session_logs_in_again(scraper):
    # Removing the cookies makes Studie+ answer 401, the same as an expired session
    scraper.session.cookies.clear()

    response = scraper.get_schedule_raw()

    assert scraper.logged_in
    assert response.startswith("//OK["), f"Unexpected response: {response[:100]!r}"
