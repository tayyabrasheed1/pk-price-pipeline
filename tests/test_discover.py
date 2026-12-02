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
