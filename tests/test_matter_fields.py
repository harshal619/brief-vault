"""The forty fields on a brief, and editing them.

The design's brief form carries the whole of litigation_details. Until
these endpoints existed the form could not have matched it — there was
nowhere to put the data.
"""

from sqlalchemy import text

from tests.conftest import MATTER_A, MATTER_B

COURT = {
    "hc_type": "Writ Petition (DB)",
    "hc_no": "12950",
    "hc_year": "2026",
    "stamp_no": "28540",
    "stamp_year": "2026",
    "territorial_bench": "Aurangabad",
    "side": "civil",
    "act": "Constitution of India, Art. 226",
}
PARTIES = {
    "party_role": "respondent",
    "petitioner": "Bharat Dalit Sevak Sangh",
    "respondent": "State of Maharashtra & 3 ors.",
    "respondent_count": 4,
}


class TestCreateWithCourtFields:
    def test_a_brief_can_be_created_with_the_whole_form(self, client, auth_a):
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "matter_number": "971301",
                "short_title": "Full form",
                "matter_type": "litigation",
                "litigation": {**COURT, **PARTIES},
            },
        )
        assert resp.status_code == 201

    def test_the_court_fields_come_back_on_the_detail(self, client, auth_a):
        created = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "matter_number": "971302",
                "short_title": "Round trip",
                "matter_type": "litigation",
                "litigation": {**COURT, **PARTIES},
            },
        ).json()
        got = client.get(f"/v1/matters/{created['id']}", headers=auth_a).json()
        assert got["litigation"]["hc_no"] == "12950"
        assert got["litigation"]["petitioner"] == "Bharat Dalit Sevak Sangh"
        assert got["litigation"]["respondent_count"] == 4
        assert got["litigation"]["side"] == "civil"

    def test_two_required_fields_are_still_enough(self, client, auth_a):
        """The whole point of the empty state: no court fields at all."""
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={"matter_number": "971303", "short_title": "Bare"},
        )
        assert resp.status_code == 201
        got = client.get(f"/v1/matters/{resp.json()['id']}", headers=auth_a).json()
        assert got["litigation"] is None

    def test_an_untouched_field_stays_null_not_empty_string(self, client, auth_a):
        """A blank input must not become '' in the database, or every
        'is it set?' check downstream has to know about both."""
        created = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "matter_number": "971304",
                "short_title": "Partial",
                "matter_type": "litigation",
                "litigation": {"hc_no": "12950"},
            },
        ).json()
        got = client.get(f"/v1/matters/{created['id']}", headers=auth_a).json()
        assert got["litigation"]["hc_no"] == "12950"
        assert got["litigation"]["stamp_no"] is None

    def test_oversized_court_field_is_rejected(self, client, auth_a):
        resp = client.post(
            "/v1/matters",
            headers=auth_a,
            json={
                "matter_number": "971305",
                "short_title": "Too long",
                "matter_type": "litigation",
                "litigation": {"act": "x" * 5000},
            },
        )
        assert resp.status_code == 422


class TestEditing:
    def test_a_brief_can_be_edited(self, client, auth_a):
        resp = client.patch(
            f"/v1/matters/{MATTER_A}",
            headers=auth_a,
            json={"short_title": "Renamed in place"},
        )
        assert resp.status_code == 200
        assert resp.json()["short_title"] == "Renamed in place"

    def test_patching_one_field_leaves_the_rest_alone(self, client, auth_a):
        """The reason it is PATCH and not PUT: a form that sends one
        corrected Stamp No. must not wipe the other thirty-nine fields."""
        client.patch(
            f"/v1/matters/{MATTER_A}",
            headers=auth_a,
            json={"matter_type": "litigation", "litigation": {**COURT, **PARTIES}},
        )
        client.patch(
            f"/v1/matters/{MATTER_A}",
            headers=auth_a,
            json={"litigation": {"stamp_no": "99999"}},
        )
        got = client.get(f"/v1/matters/{MATTER_A}", headers=auth_a).json()
        assert got["litigation"]["stamp_no"] == "99999"
        assert got["litigation"]["hc_no"] == "12950", "an untouched field was wiped"
        assert got["litigation"]["petitioner"] == "Bharat Dalit Sevak Sangh"

    def test_court_fields_can_be_added_to_an_existing_brief(self, client, auth_a):
        """A brief created bare, filled in later — the path a case-tracking
        lawyer takes if they ever start maintaining fields."""
        created = client.post(
            "/v1/matters",
            headers=auth_a,
            json={"matter_number": "971306", "short_title": "Later"},
        ).json()
        client.patch(
            f"/v1/matters/{created['id']}",
            headers=auth_a,
            json={"matter_type": "litigation", "litigation": COURT},
        )
        got = client.get(f"/v1/matters/{created['id']}", headers=auth_a).json()
        assert got["litigation"]["hc_no"] == "12950"

    def test_editing_another_firms_brief_is_a_404(self, client, auth_a):
        resp = client.patch(
            f"/v1/matters/{MATTER_B}", headers=auth_a, json={"short_title": "Theirs"}
        )
        assert resp.status_code == 404

    def test_a_duplicate_brief_number_is_a_409_on_edit_too(self, client, auth_a):
        client.post(
            "/v1/matters",
            headers=auth_a,
            json={"matter_number": "971307", "short_title": "Other"},
        )
        resp = client.patch(
            f"/v1/matters/{MATTER_A}", headers=auth_a, json={"matter_number": "971307"}
        )
        assert resp.status_code == 409

    def test_the_edit_is_audited_without_copying_the_values(
        self, client, auth_a, owner_engine
    ):
        """An audit row records which fields changed, never what they
        changed to — it is not a second copy of privileged case detail."""
        client.patch(
            f"/v1/matters/{MATTER_A}",
            headers=auth_a,
            json={"short_title": "Audited edit"},
        )
        with owner_engine.begin() as conn:
            row = conn.execute(
                text("""
                    SELECT action, metadata FROM audit_log
                     WHERE entity_type = 'matter' AND action = 'update'
                """)
            ).one()
        assert row.metadata["changed"] == ["short_title"]
        assert "Audited edit" not in str(row.metadata)
