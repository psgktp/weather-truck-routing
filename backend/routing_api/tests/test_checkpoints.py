"""Automated tests for checkpoint generation and ETA interpolation."""

from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from routing_api.services.checkpoints import METERS_PER_MILE, generate_route_checkpoints


def _make_straight_route(total_miles: float, duration_seconds: int, progress_points=None) -> dict:
    total_meters = total_miles * METERS_PER_MILE
    # ~1 degree lat ~ 69 miles; simple realistic coordinates along a meridian
    end_lat = 40.0 + (total_miles / 69.0)
    return {
        "route_id": "route-1",
        "is_primary": True,
        "distance_miles": round(total_miles, 2),
        "distance_meters": int(round(total_meters)),
        "duration_seconds": duration_seconds,
        "duration_formatted": "1h 0m",
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [-87.6298, 40.0],
                [-87.6298, (40.0 + end_lat) / 2.0],
                [-87.6298, end_lat],
            ],
        },
        "progress_points": progress_points or [],
    }


class CheckpointGenerationTests(SimpleTestCase):
    def setUp(self):
        self.departure = datetime(2026, 12, 17, 14, 0, 0, tzinfo=timezone.utc)

    def test_intervals_10_25_and_50_miles(self):
        route = _make_straight_route(total_miles=60.0, duration_seconds=3600)

        cp10, seg10 = generate_route_checkpoints(route, 10, self.departure)
        self.assertEqual([c["distance_from_origin_miles"] for c in cp10], [0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
        self.assertEqual(len(seg10), 6)

        cp25, seg25 = generate_route_checkpoints(route, 25, self.departure)
        self.assertEqual([c["distance_from_origin_miles"] for c in cp25], [0.0, 25.0, 50.0, 60.0])
        self.assertEqual([s["distance_miles"] for s in seg25], [25.0, 25.0, 10.0])

        cp50, seg50 = generate_route_checkpoints(route, 50, self.departure)
        self.assertEqual([c["distance_from_origin_miles"] for c in cp50], [0.0, 50.0, 60.0])
        self.assertEqual([s["distance_miles"] for s in seg50], [50.0, 10.0])

    def test_short_route_includes_origin_and_destination_only(self):
        route = _make_straight_route(total_miles=6.5, duration_seconds=600)
        cps, segs = generate_route_checkpoints(route, 25, self.departure)
        self.assertEqual(len(cps), 2)
        self.assertEqual([c["distance_from_origin_miles"] for c in cps], [0.0, 6.5])
        self.assertEqual(len(segs), 1)
        self.assertEqual(segs[0]["distance_miles"], 6.5)

    def test_exact_multiple_does_not_duplicate_destination(self):
        route = _make_straight_route(total_miles=50.0, duration_seconds=3000)
        cps, segs = generate_route_checkpoints(route, 25, self.departure)
        self.assertEqual([c["distance_from_origin_miles"] for c in cps], [0.0, 25.0, 50.0])
        self.assertEqual(len(segs), 2)

    def test_eta_interpolation_uses_cumulative_progress_data(self):
        total_m = int(round(50.0 * METERS_PER_MILE))
        half_m = int(round(25.0 * METERS_PER_MILE))
        # First 25 miles take 2400s (slow traffic), second 25 miles take 1200s (fast highway)
        progress = [
            {"distance_meters": 0, "travel_time_seconds": 0, "latitude": 40.0, "longitude": -87.6298},
            {"distance_meters": half_m, "travel_time_seconds": 2400, "latitude": 40.36, "longitude": -87.6298},
            {"distance_meters": total_m, "travel_time_seconds": 3600, "latitude": 40.72, "longitude": -87.6298},
        ]
        route = _make_straight_route(total_miles=50.0, duration_seconds=3600, progress_points=progress)
        cps, _ = generate_route_checkpoints(route, 25, self.departure)

        self.assertEqual(cps[0]["_eta_utc"], self.departure)
        self.assertLess(
            abs((cps[1]["_eta_utc"] - (self.departure + timedelta(seconds=2400))).total_seconds()),
            1.0,
        )
        self.assertEqual(cps[2]["_eta_utc"], self.departure + timedelta(seconds=3600))
