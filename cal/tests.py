from django.test import TestCase, Client, TransactionTestCase
from django.contrib.auth.models import User
from django.urls import reverse
from cal.models import Calendar, Event
from cal.consumers import CalendarConsumer
from channels.testing import WebsocketCommunicator
from config.asgi import application
from asgiref.sync import async_to_sync
from dateutil import parser
from dateutil.rrule import rrule, rruleset, DAILY, WEEKLY, MONTHLY, YEARLY
import asyncio
import json
from datetime import datetime, timedelta
import pytz

class CMEInternalScheduleTests(TestCase):
    def setUp(self):
        # Create users: Staff Officer (Admin) and Cadet (Regular User)
        self.staff_user = User.objects.create_user(
            username='officer_sharma',
            password='password123',
            is_staff=True
        )
        self.regular_user = User.objects.create_user(
            username='cadet_rahul',
            password='password123',
            is_staff=False
        )
        self.other_user = User.objects.create_user(
            username='cadet_priya',
            password='password123',
            is_staff=False
        )

        # Create clients
        self.staff_client = Client()
        self.staff_client.login(username='officer_sharma', password='password123')

        self.regular_client = Client()
        self.regular_client.login(username='cadet_rahul', password='password123')

        # Create an Internal CME Schedule
        self.cme_schedule = Calendar.objects.create(
            name='CME Master Training Programme 2026',
            user=self.staff_user,
            is_internal=True,
            is_public=True
        )

        # Create a personal calendar for cadet_rahul
        self.cadet_calendar = Calendar.objects.create(
            name='Rahul Personal',
            user=self.regular_user,
            is_internal=False,
            is_public=False
        )

        # Create a sample event in the CME schedule
        now = datetime.now(pytz.utc)
        self.cme_event = Event.objects.create(
            calendar=self.cme_schedule,
            user=self.staff_user,
            title='Brigade Parade Drill',
            description='Mandatory drill at Parade Ground',
            location='Main Parade Ground, CME Pune',
            start_date=now,
            end_date=now + timedelta(hours=2),
            color='#d50000',
            all_day=False
        )

    def test_internal_schedule_creation_by_staff(self):
        """Staff users should be able to create an Internal CME Schedule."""
        response = self.staff_client.post(reverse('create_calendar'), {
            'name': 'Combat Engineers Field Exercise',
            'is_internal': 'on'
        })
        self.assertEqual(response.status_code, 302)
        created_cal = Calendar.objects.filter(name='Combat Engineers Field Exercise').first()
        self.assertIsNotNone(created_cal)
        self.assertTrue(created_cal.is_internal)
        self.assertTrue(created_cal.is_public)

    def test_internal_schedule_creation_by_regular_user_fails(self):
        """Non-staff users cannot create an internal schedule even if they pass is_internal."""
        response = self.regular_client.post(reverse('create_calendar'), {
            'name': 'Cadet Unauthorized Schedule',
            'is_internal': 'on'
        })
        self.assertEqual(response.status_code, 302)
        created_cal = Calendar.objects.filter(name='Cadet Unauthorized Schedule').first()
        self.assertIsNotNone(created_cal)
        # Should NOT be internal because user is not staff
        self.assertFalse(created_cal.is_internal)

    def test_automatic_internal_schedule_distribution(self):
        """Internal CME schedules should be automatically accessible to all authenticated users without subscribing."""
        response = self.regular_client.get(reverse('calendar'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('internal_schedules', response.context)
        # Internal schedule is in internal_schedules
        internal_uuids = [c.uuid for c in response.context['internal_schedules']]
        self.assertIn(self.cme_schedule.uuid, internal_uuids)

    def test_cadet_can_view_internal_schedule(self):
        """A regular cadet should be able to view the internal CME schedule and see its events."""
        response = self.regular_client.get(f"/?calendar_uuid={self.cme_schedule.uuid}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_calendar'].uuid, self.cme_schedule.uuid)
        # Cadet should have read-only access (can_edit == False)
        self.assertFalse(response.context['can_edit'])
        # The event should be in the initial events JSON
        self.assertIn('Brigade Parade Drill', response.context['initial_events_json'])

    def test_staff_has_edit_permission_on_internal_schedule(self):
        """Staff users should have edit permission (can_edit == True) on internal schedules."""
        response = self.staff_client.get(f"/?calendar_uuid={self.cme_schedule.uuid}")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['can_edit'])

    def test_cadet_cannot_rename_internal_schedule(self):
        """Non-staff users cannot rename an internal CME schedule."""
        response = self.regular_client.post(reverse('rename_calendar', args=[self.cme_schedule.uuid]), {
            'name': 'Hacked Schedule Name'
        })
        self.cme_schedule.refresh_from_db()
        self.assertEqual(self.cme_schedule.name, 'CME Master Training Programme 2026')

    def test_staff_can_rename_internal_schedule(self):
        """Staff users can rename an internal CME schedule."""
        response = self.staff_client.post(reverse('rename_calendar', args=[self.cme_schedule.uuid]), {
            'name': 'Updated CME Master Programme'
        })
        self.cme_schedule.refresh_from_db()
        self.assertEqual(self.cme_schedule.name, 'Updated CME Master Programme')

    def test_cadet_cannot_delete_internal_schedule(self):
        """Non-staff users cannot delete an internal CME schedule."""
        response = self.regular_client.post(reverse('delete_calendar', args=[self.cme_schedule.uuid]))
        self.assertTrue(Calendar.objects.filter(uuid=self.cme_schedule.uuid).exists())

    def test_consumer_permissions_create_event(self):
        """WebSocket consumer: regular user cannot create events on internal schedule; staff can."""
        consumer = CalendarConsumer()
        now = datetime.now(pytz.utc).isoformat()
        data = {
            'calendar_id': str(self.cme_schedule.uuid),
            'title': 'Cadet Unauthorized Event',
            'start': now,
            'end': now
        }

        # Regular user scope
        consumer.scope = {'user': self.regular_user}
        res_regular = async_to_sync(consumer.create_event)(data)
        self.assertIsNone(res_regular, "Regular user should be rejected from creating event on internal schedule")

        # Staff user scope
        consumer.scope = {'user': self.staff_user}
        staff_data = {
            'calendar_id': str(self.cme_schedule.uuid),
            'title': 'Staff Official Lecture',
            'start': now,
            'end': now
        }
        res_staff = async_to_sync(consumer.create_event)(staff_data)
        self.assertIsNotNone(res_staff, "Staff user should be allowed to create event on internal schedule")
        self.assertEqual(res_staff['title'], 'Staff Official Lecture')

    def test_consumer_permissions_update_event(self):
        """WebSocket consumer: regular user cannot edit an internal schedule event; staff can."""
        consumer = CalendarConsumer()
        now = datetime.now(pytz.utc).isoformat()
        update_data = {
            'id': self.cme_event.id,
            'title': 'Cadet Tampered Title',
            'start': now,
            'end': now
        }

        # Regular user scope
        consumer.scope = {'user': self.regular_user}
        res_regular = async_to_sync(consumer.update_event)(update_data)
        self.assertIsNone(res_regular, "Regular user should be rejected from modifying internal schedule event")
        self.cme_event.refresh_from_db()
        self.assertEqual(self.cme_event.title, 'Brigade Parade Drill')

        # Staff user scope
        consumer.scope = {'user': self.staff_user}
        staff_update = {
            'id': self.cme_event.id,
            'title': 'Brigade Parade Drill - Rescheduled',
            'start': now,
            'end': now
        }
        res_staff = async_to_sync(consumer.update_event)(staff_update)
        self.assertIsNotNone(res_staff)
        self.cme_event.refresh_from_db()
        self.assertEqual(self.cme_event.title, 'Brigade Parade Drill - Rescheduled')

    def test_consumer_permissions_delete_event(self):
        """WebSocket consumer: regular user cannot delete internal schedule event; staff can."""
        consumer = CalendarConsumer()
        del_data = {'id': self.cme_event.id, 'delete_mode': 'all'}

        # Regular user scope
        consumer.scope = {'user': self.regular_user}
        res_regular = async_to_sync(consumer.delete_event)(del_data)
        self.assertIsNone(res_regular)
        self.assertTrue(Event.objects.filter(id=self.cme_event.id).exists())

        # Staff user scope
        consumer.scope = {'user': self.staff_user}
        res_staff = async_to_sync(consumer.delete_event)(del_data)
        self.assertIsNotNone(res_staff)
        self.assertEqual(res_staff['action'], 'delete')
        self.assertFalse(Event.objects.filter(id=self.cme_event.id).exists())

    def test_private_calendar_access_control(self):
        """Private calendar should not be accessible by unauthorized users."""
        consumer = CalendarConsumer()
        consumer.scope = {'user': self.other_user}
        has_access = async_to_sync(consumer.check_calendar_access)(str(self.cadet_calendar.uuid))
        self.assertFalse(has_access, "Other users should not have access to a private calendar")

        # But internal schedule should be accessible to all authenticated users
        has_internal_access = async_to_sync(consumer.check_calendar_access)(str(self.cme_schedule.uuid))
        self.assertTrue(has_internal_access, "All authenticated users should have access to internal CME schedule")



FREQ_MAP = {
    'daily': DAILY,
    'weekly': WEEKLY,
    'monthly': MONTHLY,
    'yearly': YEARLY,
}


def expand_occurrences(event_dict, window_end):
    """Expand an Event.to_dict() payload using RFC 5545 inclusive UNTIL and EXDATE rules."""
    dtstart = parser.isoparse(event_dict['start']).astimezone(pytz.utc)
    if not event_dict.get('rrule'):
        return [dtstart]

    until = (
        parser.isoparse(event_dict['recurrenceUntil']).astimezone(pytz.utc)
        if event_dict.get('recurrenceUntil')
        else window_end
    )
    if until < dtstart:
        return []

    rset = rruleset()
    rset.rrule(rrule(FREQ_MAP[event_dict['rrule']], dtstart=dtstart, until=until))
    if event_dict.get('exdates'):
        for item in event_dict['exdates'].split(','):
            item = item.strip()
            if item:
                rset.exdate(parser.isoparse(item).astimezone(pytz.utc))
    return list(rset)


class RecurringEventDeletionTests(TestCase):
    def setUp(self):
        self.ist = pytz.timezone('Asia/Kolkata')
        self.staff_user = User.objects.create_user(
            username='cme_officer', password='password123', is_staff=True
        )
        self.cadet_user = User.objects.create_user(
            username='cme_cadet', password='password123', is_staff=False
        )
        self.internal_cal = Calendar.objects.create(
            name='CME Training Schedule',
            user=self.staff_user,
            is_internal=True,
            is_public=True,
        )
        self.personal_cal = Calendar.objects.create(
            name='Officer Personal',
            user=self.staff_user,
            is_internal=False,
            is_public=False,
        )
        self.cadet_cal = Calendar.objects.create(
            name='Cadet Personal',
            user=self.cadet_user,
            is_internal=False,
            is_public=False,
        )

        # Timed daily recurring event starting Dec 10 09:00 IST (= 03:30 UTC)
        start_ist = self.ist.localize(datetime(2026, 12, 10, 9, 0))
        self.timed_event = Event.objects.create(
            calendar=self.internal_cal,
            user=self.staff_user,
            title='Morning PT Drill',
            start_date=start_ist.astimezone(pytz.utc),
            end_date=(start_ist + timedelta(hours=1)).astimezone(pytz.utc),
            recurring_rule='daily',
            all_day=False,
        )

        # All-day daily recurring event starting Dec 10 00:00 UTC (as created by JS Date().toISOString())
        self.allday_event = Event.objects.create(
            calendar=self.internal_cal,
            user=self.staff_user,
            title='Field Duty Roster',
            start_date=datetime(2026, 12, 10, 0, 0, tzinfo=pytz.utc),
            end_date=datetime(2026, 12, 10, 0, 0, tzinfo=pytz.utc),
            recurring_rule='daily',
            all_day=True,
        )

        # Unrelated recurring event that must remain untouched
        self.unrelated_event = Event.objects.create(
            calendar=self.internal_cal,
            user=self.staff_user,
            title='Evening Roll Call',
            start_date=datetime(2026, 12, 10, 12, 0, tzinfo=pytz.utc),
            end_date=datetime(2026, 12, 10, 13, 0, tzinfo=pytz.utc),
            recurring_rule='daily',
            all_day=False,
        )

        self.window_end = datetime(2026, 12, 16, 23, 59, 59, tzinfo=pytz.utc)

    def _delete(self, user, payload):
        consumer = CalendarConsumer()
        consumer.scope = {'user': user}
        return async_to_sync(consumer.delete_event)(payload)

    def test_delete_single_timed_recurring_occurrence_in_ist(self):
        """Deleting 'this' occurrence in IST (+05:30) removes only Dec 12 and persists on reload."""
        res = self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'this',
            'occurrence_date': '2026-12-12T09:00:00+05:30',
        })
        self.assertIsNotNone(res)
        self.assertEqual(res['action'], 'update')
        self.assertEqual(res['delete_mode'], 'this')

        self.timed_event.refresh_from_db()
        occurrences = expand_occurrences(self.timed_event.to_dict(), self.window_end)
        dates = [dt.astimezone(self.ist).date().isoformat() for dt in occurrences]
        self.assertEqual(dates, [
            '2026-12-10', '2026-12-11', '2026-12-13', '2026-12-14', '2026-12-15', '2026-12-16'
        ])
        self.assertNotIn('2026-12-12', dates)

    def test_delete_single_allday_recurring_occurrence(self):
        """Deleting 'this' on an all-day recurring event with date-only startStr excludes Dec 12."""
        res = self._delete(self.staff_user, {
            'id': self.allday_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'this',
            'occurrence_date': '2026-12-12',
        })
        self.assertIsNotNone(res)
        self.assertEqual(res['action'], 'update')

        self.allday_event.refresh_from_db()
        self.assertEqual(self.allday_event.exception_dates, '2026-12-12T00:00:00+00:00')
        occurrences = expand_occurrences(self.allday_event.to_dict(), self.window_end)
        dates = [dt.date().isoformat() for dt in occurrences]
        self.assertEqual(dates, [
            '2026-12-10', '2026-12-11', '2026-12-13', '2026-12-14', '2026-12-15', '2026-12-16'
        ])

    def test_delete_selected_and_following_occurrences(self):
        """Deleting 'following' from Dec 13 removes Dec 13+ (including Dec 13) and keeps Dec 10-12."""
        res = self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-13T09:00:00+05:30',
        })
        self.assertIsNotNone(res)
        self.assertEqual(res['action'], 'update')
        self.assertEqual(res['delete_mode'], 'following')

        self.timed_event.refresh_from_db()
        occurrences = expand_occurrences(self.timed_event.to_dict(), self.window_end)
        dates = [dt.astimezone(self.ist).date().isoformat() for dt in occurrences]
        self.assertEqual(dates, ['2026-12-10', '2026-12-11', '2026-12-12'])

        # Unrelated event must be completely preserved
        self.unrelated_event.refresh_from_db()
        unrelated_dates = [
            dt.date().isoformat()
            for dt in expand_occurrences(self.unrelated_event.to_dict(), self.window_end)
        ]
        self.assertEqual(len(unrelated_dates), 7)

    def test_delete_following_from_first_occurrence_deletes_entire_series(self):
        """Deleting 'following' from the first occurrence removes the whole Event row."""
        res = self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-10T09:00:00+05:30',
        })
        self.assertIsNotNone(res)
        self.assertEqual(res['action'], 'delete')
        self.assertFalse(Event.objects.filter(id=self.timed_event.id).exists())
        self.assertTrue(Event.objects.filter(id=self.unrelated_event.id).exists())

    def test_delete_following_from_last_occurrence(self):
        """Deleting 'following' from the last remaining occurrence removes only that last occurrence."""
        # Truncate so Dec 13 is the last occurrence (Dec 10, 11, 12, 13)
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-14T09:00:00+05:30',
        })
        # Now delete the last occurrence (Dec 13) with 'following'
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-13T09:00:00+05:30',
        })
        self.timed_event.refresh_from_db()
        occurrences = expand_occurrences(self.timed_event.to_dict(), self.window_end)
        dates = [dt.astimezone(self.ist).date().isoformat() for dt in occurrences]
        self.assertEqual(dates, ['2026-12-10', '2026-12-11', '2026-12-12'])

    def test_delete_entire_recurring_series(self):
        """Deleting with 'all' removes the recurring Event completely and preserves unrelated events."""
        res = self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'all',
            'occurrence_date': '2026-12-12T09:00:00+05:30',
        })
        self.assertEqual(res['action'], 'delete')
        self.assertFalse(Event.objects.filter(id=self.timed_event.id).exists())
        self.assertTrue(Event.objects.filter(id=self.unrelated_event.id).exists())

    def test_repeated_partial_deletions_never_restore_deleted_occurrences(self):
        """Repeated partial deletions (including out-of-order/stale following) never restore deleted dates."""
        # 1. Delete Dec 11 ('this')
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'this',
            'occurrence_date': '2026-12-11T09:00:00+05:30',
        })
        # 2. Duplicate 'this' for Dec 11 in UTC format -> should not duplicate exdate
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'this',
            'occurrence_date': '2026-12-11T03:30:00Z',
        })
        self.timed_event.refresh_from_db()
        self.assertEqual(len(self.timed_event.exception_dates.split(',')), 1)

        # 3. Delete Dec 14 and following ('following')
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-14T09:00:00+05:30',
        })

        # 4. Stale 'following' for Dec 16 must NOT extend recurrence_until back to Dec 16!
        self._delete(self.staff_user, {
            'id': self.timed_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-16T09:00:00+05:30',
        })

        self.timed_event.refresh_from_db()
        occurrences = expand_occurrences(self.timed_event.to_dict(), self.window_end)
        dates = [dt.astimezone(self.ist).date().isoformat() for dt in occurrences]
        self.assertEqual(dates, ['2026-12-10', '2026-12-12', '2026-12-13'])

    def test_unauthorized_recurring_deletion_and_readonly_ui_guards(self):
        """Cadet cannot delete recurring occurrences via consumer and sees read-only modal guards."""
        for mode in ('this', 'following', 'all'):
            res = self._delete(self.cadet_user, {
                'id': self.timed_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': mode,
                'occurrence_date': '2026-12-12T09:00:00+05:30',
            })
            self.assertIsNone(res)

        self.timed_event.refresh_from_db()
        self.assertIsNone(self.timed_event.exception_dates)
        self.assertIsNone(self.timed_event.recurrence_until)

        # Verify frontend renders read-only guards for cadet
        cadet_client = Client()
        cadet_client.login(username='cme_cadet', password='password123')
        resp = cadet_client.get(f"/?calendar_uuid={self.internal_cal.uuid}")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context['can_edit'])
        html = resp.content.decode('utf-8')
        self.assertIn('const canEditCalendar = false;', html)
        self.assertIn("document.getElementById('deleteBtn').style.display = canEditCalendar ? 'block' : 'none';", html)

        # Verify preview mode also passes can_edit=False
        preview_resp = cadet_client.get(reverse('preview_calendar', args=[self.internal_cal.uuid]))
        self.assertEqual(preview_resp.status_code, 200)
        self.assertFalse(preview_resp.context['can_edit'])

    def test_allday_recurring_following_and_all_deletion(self):
        """All-day recurring 'following' truncates cleanly with date-only input and deletes series on 1st."""
        res = self._delete(self.staff_user, {
            'id': self.allday_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-13',
        })
        self.assertIsNotNone(res)
        self.assertEqual(res['action'], 'update')
        self.allday_event.refresh_from_db()
        dates = [dt.date().isoformat() for dt in expand_occurrences(self.allday_event.to_dict(), self.window_end)]
        self.assertEqual(dates, ['2026-12-10', '2026-12-11', '2026-12-12'])

        # Deleting from the first occurrence removes the whole all-day series
        res_first = self._delete(self.staff_user, {
            'id': self.allday_event.id,
            'calendar_id': str(self.internal_cal.uuid),
            'delete_mode': 'following',
            'occurrence_date': '2026-12-10',
        })
        self.assertEqual(res_first['action'], 'delete')
        self.assertFalse(Event.objects.filter(id=self.allday_event.id).exists())

    def test_allday_build_event_object_rendering_fix(self):
        """Rendered calendar template handles allDay recurring duration and date-only rrule fields."""
        staff_client = Client()
        staff_client.login(username='cme_officer', password='password123')
        resp = staff_client.get(f"/?calendar_uuid={self.internal_cal.uuid}")
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('evt.allDay && evt.start ? evt.start.slice(0, 10) : evt.start', html)
        self.assertIn('if (evt.allDay) {', html)
        self.assertIn('} else if (diff > 0) {', html)


class RecurringWebSocketSyncTests(TransactionTestCase):
    def setUp(self):
        self.staff_user = User.objects.create_user(
            username='ws_staff', password='password123', is_staff=True
        )
        self.cadet_user = User.objects.create_user(
            username='ws_cadet', password='password123', is_staff=False
        )
        self.internal_cal = Calendar.objects.create(
            name='CME WS Schedule',
            user=self.staff_user,
            is_internal=True,
            is_public=True,
        )
        self.other_cal = Calendar.objects.create(
            name='Staff Private Calendar',
            user=self.staff_user,
            is_internal=False,
            is_public=False,
        )
        self.internal_event = Event.objects.create(
            calendar=self.internal_cal,
            user=self.staff_user,
            title='WS Daily Briefing',
            start_date=datetime(2026, 12, 10, 3, 30, tzinfo=pytz.utc),
            end_date=datetime(2026, 12, 10, 4, 30, tzinfo=pytz.utc),
            recurring_rule='daily',
        )
        self.private_event = Event.objects.create(
            calendar=self.other_cal,
            user=self.staff_user,
            title='Private Appointment',
            start_date=datetime(2026, 12, 10, 6, 0, tzinfo=pytz.utc),
            end_date=datetime(2026, 12, 10, 7, 0, tzinfo=pytz.utc),
            recurring_rule='daily',
        )

    def test_websocket_sync_all_three_modes_and_cross_calendar_isolation(self):
        """Staff recurring deletions sync to cadet across all 3 modes; forged calendar IDs are isolated."""
        async def run():
            staff_ws = WebsocketCommunicator(application, f'/ws/calendar/?calendar_id={self.internal_cal.uuid}')
            staff_ws.scope['user'] = self.staff_user

            cadet_ws = WebsocketCommunicator(application, f'/ws/calendar/?calendar_id={self.internal_cal.uuid}')
            cadet_ws.scope['user'] = self.cadet_user

            # Cadet tries to connect to staff's private calendar room
            cadet_private_ws = WebsocketCommunicator(application, f'/ws/calendar/?calendar_id={self.other_cal.uuid}')
            cadet_private_ws.scope['user'] = self.cadet_user

            ok_s, _ = await staff_ws.connect()
            ok_c, _ = await cadet_ws.connect()
            ok_p, _ = await cadet_private_ws.connect()
            self.assertTrue(ok_s and ok_c and ok_p)

            # 1. Forged calendar_id: staff sends internal_cal.uuid while targeting private_event
            await staff_ws.send_json_to({
                'action': 'delete',
                'id': self.private_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': 'all',
            })
            self.assertTrue(await cadet_ws.receive_nothing())
            self.assertTrue(await cadet_private_ws.receive_nothing())
            self.assertTrue(await asyncio.to_thread(Event.objects.filter(id=self.private_event.id).exists))

            # 2. Private calendar deletion must never reach cadet_private_ws or cadet_ws
            await staff_ws.send_json_to({
                'action': 'delete',
                'id': self.private_event.id,
                'calendar_id': str(self.other_cal.uuid),
                'delete_mode': 'this',
                'occurrence_date': '2026-12-11T11:30:00+05:30',
            })
            self.assertTrue(await cadet_ws.receive_nothing())
            self.assertTrue(await cadet_private_ws.receive_nothing())

            # 3. Cadet cannot delete internal recurring event over WS
            await cadet_ws.send_json_to({
                'action': 'delete',
                'id': self.internal_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': 'this',
                'occurrence_date': '2026-12-11T09:00:00+05:30',
            })
            self.assertTrue(await staff_ws.receive_nothing())

            # 4. Staff deletes 'this' -> both staff and cadet receive update with delete_mode='this'
            await staff_ws.send_json_to({
                'action': 'delete',
                'id': self.internal_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': 'this',
                'occurrence_date': '2026-12-11T09:00:00+05:30',
            })
            s_msg = await staff_ws.receive_json_from()
            c_msg = await cadet_ws.receive_json_from()
            self.assertEqual(s_msg['action'], 'update')
            self.assertEqual(c_msg['action'], 'update')
            self.assertEqual(c_msg['delete_mode'], 'this')
            self.assertEqual(c_msg['event']['calendar_id'], str(self.internal_cal.uuid))
            self.assertEqual(c_msg['event']['exdates'], '2026-12-11T03:30:00+00:00')

            # 5. Staff deletes 'following' -> both receive update with delete_mode='following' & exclusive until
            await staff_ws.send_json_to({
                'action': 'delete',
                'id': self.internal_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': 'following',
                'occurrence_date': '2026-12-13T09:00:00+05:30',
            })
            s_msg2 = await staff_ws.receive_json_from()
            c_msg2 = await cadet_ws.receive_json_from()
            self.assertEqual(c_msg2['action'], 'update')
            self.assertEqual(c_msg2['delete_mode'], 'following')
            self.assertEqual(c_msg2['event']['recurrenceUntil'], '2026-12-13T03:29:59+00:00')

            # 6. Staff deletes 'all' -> both receive delete
            await staff_ws.send_json_to({
                'action': 'delete',
                'id': self.internal_event.id,
                'calendar_id': str(self.internal_cal.uuid),
                'delete_mode': 'all',
                'occurrence_date': '2026-12-10T09:00:00+05:30',
            })
            s_msg3 = await staff_ws.receive_json_from()
            c_msg3 = await cadet_ws.receive_json_from()
            self.assertEqual(s_msg3['action'], 'delete')
            self.assertEqual(c_msg3['action'], 'delete')
            self.assertEqual(c_msg3['event']['calendar_id'], str(self.internal_cal.uuid))

            await staff_ws.disconnect()
            await cadet_ws.disconnect()
            await cadet_private_ws.disconnect()

        asyncio.run(run())
