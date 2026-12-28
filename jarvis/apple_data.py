"""Calendar and Contacts through Apple's frameworks (EventKit, Contacts).

macOS only grants these to a real app with usage descriptions in its Info.plist, so they are used
when Jarvis runs as Jarvis.app (scripts/build_app.py). Run any other way (python -m jarvis), the
callers fall back to scripting the Calendar and Contacts apps.

Compared with the scripts: no app has to open in the background (lookups take milliseconds, not
4-9 seconds), and repeating events show on every day they happen.
"""

import threading
from datetime import date, datetime, timedelta

BUNDLE_ID = "com.jarvis.assistant"
ACCESS_TIMEOUT = 120  # seconds to wait for the user to answer a permission prompt
CALENDAR_OFF = ("Calendar access is off for Jarvis. Turn it on in System Settings, Privacy and Security, "
                "Calendars.")
CONTACTS_OFF = ("Contacts access is off for Jarvis. Turn it on in System Settings, Privacy and Security, "
                "Contacts.")


def in_app() -> bool:
    from Foundation import NSBundle
    return NSBundle.mainBundle().bundleIdentifier() == BUNDLE_ID


def _wait_for(request) -> bool:
    """Runs request(completion) and waits for the completion handler's granted flag."""
    done, result = threading.Event(), {}

    # A def, not a lambda: PyObjC rejects a block that returns a value where ObjC expects void.
    def completion(granted, error):
        result["granted"] = bool(granted)
        if error is not None:
            print(f"[apple_data] permission request: {error}")
        done.set()

    request(completion)
    if not done.wait(ACCESS_TIMEOUT):
        return False
    return result["granted"]


def microphone_status() -> str:
    """not asked / restricted / denied / allowed, for this process (AVFoundation)."""
    import objc
    ns = {}
    objc.loadBundle("AVFoundation", ns, bundle_path="/System/Library/Frameworks/AVFoundation.framework")
    status = ns["AVCaptureDevice"].authorizationStatusForMediaType_("soun")  # AVMediaTypeAudio
    return ["not asked", "restricted", "denied", "allowed"][status]


# ---- Calendar -----------------------------------------------------------------------------

_store = None
_store_lock = threading.Lock()


def _event_store():
    global _store
    import EventKit
    with _store_lock:
        if _store is None:
            _store = EventKit.EKEventStore.alloc().init()
        return _store


def calendar_access() -> bool:
    """True once full calendar access is granted; asks the first time."""
    import EventKit
    status = EventKit.EKEventStore.authorizationStatusForEntityType_(EventKit.EKEntityTypeEvent)
    if status == EventKit.EKAuthorizationStatusFullAccess:
        return True
    if status != EventKit.EKAuthorizationStatusNotDetermined:
        return False  # denied, restricted, or write-only
    granted = _wait_for(_event_store().requestFullAccessToEventsWithCompletion_)
    if granted:
        _event_store().reset()  # a store made before the grant doesn't see the calendars yet
    return granted


def reminders_access() -> bool:
    """True once full Reminders access is granted; asks the first time."""
    import EventKit
    status = EventKit.EKEventStore.authorizationStatusForEntityType_(EventKit.EKEntityTypeReminder)
    if status == EventKit.EKAuthorizationStatusFullAccess:
        return True
    if status != EventKit.EKAuthorizationStatusNotDetermined:
        return False
    granted = _wait_for(_event_store().requestFullAccessToRemindersWithCompletion_)
    if granted:
        _event_store().reset()
    return granted


def reminders_allowed() -> bool:
    """Granted already, without asking."""
    import EventKit
    return (in_app() and EventKit.EKEventStore.authorizationStatusForEntityType_(EventKit.EKEntityTypeReminder)
            == EventKit.EKAuthorizationStatusFullAccess)


def reminders_until(cutoff: datetime) -> list[tuple[datetime, str]]:
    """Unfinished reminders due before cutoff, overdue ones included. Read through EventKit, so the Reminders app
    isn't opened: scripting it launched the app every 10 minutes (the user, 2026-12-16)."""
    from Foundation import NSCalendar
    items = []
    for r in _incomplete(cutoff):
        parts = r.dueDateComponents()
        due = parts and NSCalendar.currentCalendar().dateFromComponents_(parts)
        if due is not None:
            items.append((_local(due), str(r.title() or "")))
    return sorted(items)


def _incomplete(cutoff: datetime | None) -> list:
    """EventKit's unfinished reminders due before cutoff; None: all of them, those without a date too."""
    store = _event_store()
    pred = store.predicateForIncompleteRemindersWithDueDateStarting_ending_calendars_(None, cutoff and _nsdate(cutoff), None)
    done, found = threading.Event(), []

    def completion(reminders):
        found.extend(reminders or [])
        done.set()

    store.fetchRemindersMatchingPredicate_completion_(pred, completion)
    if not done.wait(ACCESS_TIMEOUT):
        raise TimeoutError("Reminders didn't answer in time.")
    return found


def open_reminders(cutoff: datetime | None = None) -> list[str]:
    if not reminders_access():
        raise PermissionError("I don't have access to your reminders. Allow it in System Settings, Privacy, Reminders.")
    return [title for _, title in reminders_until(cutoff)] if cutoff else [str(r.title() or "") for r in _incomplete(None)]


def finish_reminder(title: str):
    """Marks the soonest unfinished reminder of that name as done, and looks whether it is."""
    from Foundation import NSCalendar
    def due(r): return (parts := r.dueDateComponents()) and NSCalendar.currentCalendar().dateFromComponents_(parts)
    mine = sorted((r for r in _incomplete(None) if str(r.title() or "") == title), key=lambda r: d.timeIntervalSince1970() if (d := due(r)) else float("inf"))
    if not mine:
        raise LookupError(f"I don't see a reminder called {title}.")
    mine[0].setCompleted_(True)
    ok, error = _event_store().saveReminder_commit_error_(mine[0], True, None)
    if not ok:
        raise RuntimeError(f"Reminders didn't take that: {error.localizedDescription() if error else 'no reason given'}")


def _nsdate(dt: datetime):
    from Foundation import NSDate
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


def _local(nsdate) -> datetime:
    return datetime.fromtimestamp(nsdate.timeIntervalSince1970())


def day_events(d: date) -> list[tuple[bool, int, int, str]]:
    """(all day, hour, minute, title) for every event on day d, repeating ones included."""
    if not calendar_access():
        raise PermissionError(CALENDAR_OFF)
    store = _event_store()
    start = datetime.combine(d, datetime.min.time())
    pred = store.predicateForEventsWithStartDate_endDate_calendars_(
        _nsdate(start), _nsdate(start + timedelta(days=1)), None)
    events = []
    for e in store.eventsMatchingPredicate_(pred) or []:
        begins = _local(e.startDate())
        events.append((bool(e.isAllDay()), begins.hour, begins.minute, str(e.title() or "")))
    return events


def events_between(start: datetime, end: datetime) -> list[dict]:
    """Timed (not all-day) events starting in [start, end), with what a meeting link could be in."""
    if not calendar_access():
        raise PermissionError(CALENDAR_OFF)
    store = _event_store()
    pred = store.predicateForEventsWithStartDate_endDate_calendars_(_nsdate(start), _nsdate(end), None)
    out = []
    for e in store.eventsMatchingPredicate_(pred) or []:
        begins = _local(e.startDate())
        if e.isAllDay() or not start <= begins < end:
            continue
        url = e.URL()
        out.append({"id": str(e.eventIdentifier() or ""), "start": begins, "end": _local(e.endDate()),
                    "title": str(e.title() or ""),
                    "url": str(url.absoluteString()) if url else "", "location": str(e.location() or ""),
                    "notes": str(e.notes() or "")})
    return out


def add_event(title: str, start: datetime, minutes: int):
    import EventKit
    if not calendar_access():
        raise PermissionError(CALENDAR_OFF)
    store = _event_store()
    calendar = store.defaultCalendarForNewEvents()
    if calendar is None:
        raise RuntimeError("There is no calendar I can add events to.")
    event = EventKit.EKEvent.eventWithEventStore_(store)
    event.setTitle_(title)
    event.setStartDate_(_nsdate(start))
    event.setEndDate_(_nsdate(start + timedelta(minutes=minutes)))
    event.setCalendar_(calendar)
    ok, error = store.saveEvent_span_commit_error_(event, EventKit.EKSpanThisEvent, True, None)
    if not ok:
        from jarvis.journal import NotDone
        raise NotDone(f"Calendar refused the event: {error}")


# ---- Contacts -----------------------------------------------------------------------------

def contacts_access() -> bool:
    import Contacts
    status = Contacts.CNContactStore.authorizationStatusForEntityType_(Contacts.CNEntityTypeContacts)
    if status == Contacts.CNAuthorizationStatusAuthorized:
        return True
    if status != Contacts.CNAuthorizationStatusNotDetermined:
        return False
    store = Contacts.CNContactStore.alloc().init()
    return _wait_for(lambda done: store.requestAccessForEntityType_completionHandler_(
        Contacts.CNEntityTypeContacts, done))


def find_people(name: str) -> list[dict]:
    """[{name, phones: [(label, number)], emails: [address]}] for contacts whose name matches."""
    import Contacts
    if not contacts_access():
        raise PermissionError(CONTACTS_OFF)
    store = Contacts.CNContactStore.alloc().init()
    keys = [Contacts.CNContactFormatter.descriptorForRequiredKeysForStyle_(
                Contacts.CNContactFormatterStyleFullName),
            Contacts.CNContactPhoneNumbersKey, Contacts.CNContactEmailAddressesKey]
    found, error = store.unifiedContactsMatchingPredicate_keysToFetch_error_(
        Contacts.CNContact.predicateForContactsMatchingName_(name), keys, None)
    if found is None:
        raise RuntimeError(f"Contacts lookup failed: {error}")
    people = []
    for c in found:
        full = Contacts.CNContactFormatter.stringFromContact_style_(c, Contacts.CNContactFormatterStyleFullName)
        phones = [(str(Contacts.CNLabeledValue.localizedStringForLabel_(p.label()) if p.label() else ""),
                   str(p.value().stringValue())) for p in c.phoneNumbers()]
        emails = [str(e.value()) for e in c.emailAddresses()]
        people.append({"name": str(full or name), "phones": phones, "emails": emails})
    return people


def add_contact(first: str, last: str, phone: str, email: str):
    import Contacts
    if not contacts_access():
        raise PermissionError(CONTACTS_OFF)
    contact = Contacts.CNMutableContact.alloc().init()
    contact.setGivenName_(first)
    contact.setFamilyName_(last)
    if phone:
        contact.setPhoneNumbers_([Contacts.CNLabeledValue.labeledValueWithLabel_value_(
            Contacts.CNLabelPhoneNumberMobile, Contacts.CNPhoneNumber.phoneNumberWithStringValue_(phone))])
    if email:
        contact.setEmailAddresses_([Contacts.CNLabeledValue.labeledValueWithLabel_value_(
            Contacts.CNLabelHome, email)])
    request = Contacts.CNSaveRequest.alloc().init()
    request.addContact_toContainerWithIdentifier_(contact, None)
    ok, error = Contacts.CNContactStore.alloc().init().executeSaveRequest_error_(request, None)
    if not ok:
        raise RuntimeError(f"Contacts refused the new contact: {error}")
