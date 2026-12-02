from datetime import date

from pkprices.discover import annex_links_from_html, closest_on_or_before, sbp_index_from_json

HTML = '''
var data = [
    {   date: "19-11-2026",
        annexure: "wp-content/uploads/2020/07/Annex_19.11.2026.pdf",
        annexureExcel:"wp-content/uploads/2020/07/Annex_19.11.2026.xlsx",
    },
    {   date: "17-07-2025",
        annexure: "wp-content/uploads/2020/07/Annex_17.07.2025.xlsx",
    },
    {   date: "13-07-2023",
        annexure: "wp-content/uploads/2020/07/Annex_13.07.2023.pdf",
    }];
'''


def test_annex_links_from_js_array():
    links = annex_links_from_html(HTML)
    assert list(links) == [date(2025, 7, 17), date(2026, 11, 19)]
    assert links[date(2026, 11, 19)] == "https://www.pbs.gov.pk/wp-content/uploads/2020/07/Annex_19.11.2026.xlsx"


def test_sbp_index_and_closest():
    payload = {"exchange-rates": {"weighted-average-customer-exchange-rates": {"daily": {"2026": [
        {"date": "2026-12-31", "attachment": {"url": "https://x/a-31-Dec-26.pdf"}},
        {"date": "2026-12-29", "attachment": None},
    ]}}}}
    idx = sbp_index_from_json(payload)
    assert idx == {date(2026, 12, 31): "https://x/a-31-Dec-26.pdf"}
    assert closest_on_or_before(idx, date(2027, 1, 1)) == date(2026, 12, 31)
    assert closest_on_or_before(idx, date(2027, 1, 20)) is None


def test_sbp_candidate_names_cover_observed_conventions():
    from pkprices.discover import sbp_candidate_names
    names = sbp_candidate_names(date(2026, 11, 12))
    prefix = "weighted-average-customer-exchange-rates-"
    assert names == [prefix + s for s in
                     ["12-November-2026.pdf", "12-november-2026.pdf", "12-Nov-26.pdf", "12-Nov-2026.pdf"]]


def test_sbp_local_file_matches_any_variant(tmp_path):
    from pkprices.discover import sbp_local_file
    (tmp_path / "weighted-average-customer-exchange-rates-03-july-2026.pdf").write_bytes(b"%PDF")
    assert sbp_local_file(date(2026, 7, 3), tmp_path).name.endswith("03-july-2026.pdf")
    assert sbp_local_file(date(2026, 7, 6), tmp_path) is None
