from __future__ import annotations

import unittest

from source_discovery import EndpointActivity, rank_live_source_candidates


class SourceDiscoveryTests(unittest.TestCase):
    def test_rank_live_source_candidates_prefers_event_endpoint_over_background_noise(self) -> None:
        activities = [
            EndpointActivity(
                url="https://winbet-api.egt-digital.com/api/ews-crm/public/currency/extended",
                request_count=5,
                response_count=5,
                methods={"GET"},
                resource_types={"xhr"},
                statuses=[200, 200, 200, 200, 200],
            ),
            EndpointActivity(
                url="https://winbet-api.egt-digital.com/api/sportsapi/public/sport-events/eventview/normalized/50005827566",
                request_count=3,
                response_count=3,
                methods={"GET"},
                resource_types={"xhr"},
                statuses=[200, 200, 200],
            ),
        ]

        candidates = rank_live_source_candidates(activities, event_id="50005827566")

        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].url, "https://winbet-api.egt-digital.com/api/sportsapi/public/sport-events/eventview/normalized/50005827566")
        self.assertIn("matches_event_id", candidates[0].reasons)


if __name__ == "__main__":
    unittest.main()
