import contextlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_invites as b  # noqa: E402

# Made-up guests. Real names never belong in this repository.
SAMPLE = (
    "code,names,events,party\n"
    "aaaa22,Asha & Ravi,both,2\n"
    "bbbb33,Meena,reception,1\n"
    ',"Mr & Mrs Example, and family",reception,2\n'
    "cccc44,The Example Family,both,4\n"
    "dddd55,Kamala,wedding,1\n"
)
WEDDING_ONLY_TEXT = ["Kovil", "Kochchikade", "12 February", "share.google", "Wedding Ceremony",
                     "Wedding only", "Wedding and reception", "ceremony", "Muhurtham", "muhurtham", "6.42"]
TEMPLATE = (b.ROOT / "templates" / "invite.html").read_text(encoding="utf-8")


class ParseTests(unittest.TestCase):
    def test_reads_rows_and_quoted_commas(self):
        guests = b.parse_guests(SAMPLE)
        self.assertEqual(len(guests), 5)
        self.assertEqual(guests[2]["names"], "Mr & Mrs Example, and family")
        self.assertEqual(guests[0], {"code": "aaaa22", "names": "Asha & Ravi", "events": "both", "party": 2, "stay": False})

    def test_accepts_excel_byte_order_mark_and_blank_lines(self):
        guests = b.parse_guests("﻿Code,Names,Events,Party\n,,,\nabcd,Meena,Reception,1\n")
        self.assertEqual([g["code"] for g in guests], ["abcd"])

    def test_bad_values_fail_without_naming_the_guest(self):
        for bad in ("x,Meena,ceremony,1", "x,Meena,both,0", "x,Meena,both,11", "x,Meena,both,two", "x,Meena,both,1,maybe", ",,both,1", "a!,Meena,both,1"):
            with self.assertRaises(b.GuestListError) as caught:
                b.parse_guests("code,names,events,party,stay\n" + bad + "\n")
            self.assertNotIn("Meena", str(caught.exception))
            self.assertIn("Row 2", str(caught.exception))

    def test_duplicate_codes_and_missing_columns_fail(self):
        with self.assertRaises(b.GuestListError):
            b.parse_guests("code,names,events,party\nabcd,A,both,1\nabcd,B,both,1\n")
        with self.assertRaises(b.GuestListError):
            b.parse_guests("names,events\nA,both\n")


class CodeTests(unittest.TestCase):
    def test_existing_codes_are_kept_and_blank_ones_filled(self):
        guests = b.parse_guests(SAMPLE)
        self.assertEqual(b.assign_codes(guests), 1)
        self.assertEqual([g["code"] for g in guests[:2]], ["aaaa22", "bbbb33"])
        self.assertRegex(guests[2]["code"], r"^[a-z0-9]{6}$")
        self.assertEqual(b.assign_codes(guests), 0)
        self.assertEqual(len({g["code"] for g in guests}), 5)


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.guests = b.parse_guests(SAMPLE)
        b.assign_codes(self.guests)

    def test_wedding_page_has_both_events_and_four_choices(self):
        page = b.render(TEMPLATE, self.guests[0])
        for text in ("Dear Asha &amp; Ravi", "You are invited to the wedding &amp; reception of", "Wedding Ceremony", "Wedding Reception", "Kochchikade",
                     "Pegasus Reef Hotel", 'data-countdown="2027-02-12T06:42:00+05:30"', "6.42 am to 10.15 am", "20270212T011200Z/20270212T044500Z", 'id="party-field"'):
            self.assertIn(text, page)
        self.assertEqual(page.count('name="attending"'), 4)

    def test_reception_pages_hold_no_wedding_details(self):
        for page in (b.render(TEMPLATE, self.guests[1]), b.render(TEMPLATE, self.guests[2])):
            for text in WEDDING_ONLY_TEXT:
                self.assertNotIn(text, page)
            self.assertEqual(page.count('name="attending"'), 2)
            self.assertIn("wedding reception of</p>", page)
            self.assertIn('data-countdown="2027-02-13T19:00:00+05:30"', page)

    def test_wedding_only_page_has_the_ceremony_and_no_reception(self):
        page = b.render(TEMPLATE, self.guests[4])
        for text in ("Dear Kamala", "You are invited to the wedding of</p>", "Wedding Ceremony", "Kochchikade",
                     "6.42 am to 10.15 am", 'data-countdown="2027-02-12T06:42:00+05:30"', 'data-invite="Wedding only"',
                     'data-events="Wedding"', "art/temple.jpg"):
            self.assertIn(text, page)
        for text in ("Pegasus", "Wattala", "Wedding Reception", "7 pm", "Day one", "art/reception.jpg"):
            self.assertNotIn(text, page)
        self.assertEqual(page.count('name="attending"'), 2)

    def test_shared_files_hold_no_wedding_details(self):
        for name in ("invite.js", "invite.css"):
            shared = (b.ROOT / "site" / name).read_text(encoding="utf-8")
            for text in WEDDING_ONLY_TEXT:
                self.assertNotIn(text, shared)

    def test_headcount_only_for_couples(self):
        self.assertNotIn("party-field", b.render(TEMPLATE, self.guests[1]))
        self.assertIn("party-field", b.render(TEMPLATE, self.guests[2]))

    def test_larger_parties_choose_a_headcount_up_to_their_size(self):
        page = b.render(TEMPLATE, self.guests[3])
        self.assertIn('<select id="party-count" name="party">', page)
        self.assertEqual(page.count("<option"), 4)
        self.assertIn('<option value="4" selected>4</option>', page)
        self.assertNotIn("Both of us", page)
        self.assertNotIn("party-count", b.render(TEMPLATE, self.guests[2]))

    def test_only_guests_marked_stay_choose_accommodation(self):
        for guest in self.guests:
            self.assertNotIn("ccommodation", b.render(TEMPLATE, guest))
        guest = b.parse_guests("code,names,events,party,stay\nabcd,Asha & Ravi,both,2,yes\n")[0]
        page = b.render(TEMPLATE, guest)
        self.assertIn('id="stay-field"', page)
        check_in, check_out = (re.search(rf'<select id="{name}".*?</select>', page, re.S).group(0)
                               for name in ("check-in", "check-out"))
        self.assertEqual(re.findall(r'value="(\d*)"', check_in), ["", "11", "12", "13"])
        self.assertEqual(re.findall(r'value="(\d*)"', check_out), ["12", "13", "14"])

    def test_every_page_asks_for_a_reply_by_the_first_of_january(self):
        for guest in self.guests:
            self.assertIn("Kindly reply by 1 January 2027.", b.render(TEMPLATE, guest))

    def test_pages_without_a_code_give_nothing_away(self):
        # The root page and the not-found page must not work as an invitation.
        for name in ("index.html", "404.html"):
            page = (b.ROOT / "site" / name).read_text(encoding="utf-8")
            for text in WEDDING_ONLY_TEXT + ["February", "2027", "Pegasus", "Wattala", "<form", "invite.js"]:
                self.assertNotIn(text, page)

    def test_names_are_escaped(self):
        guest = {"code": "abcd", "names": '<script>"x"</script>', "events": "reception", "party": 1}
        page = b.render(TEMPLATE, guest)
        self.assertNotIn("<script>\"x\"", page)
        self.assertIn("&lt;script&gt;&quot;x&quot;&lt;/script&gt;", page)

    def test_nothing_left_unfilled(self):
        for page in (b.render(TEMPLATE, g) for g in self.guests):
            self.assertNotIn("{{", page)
            self.assertNotIn("<!--if:", page)


class BuildTests(unittest.TestCase):
    def test_build_writes_general_page_guest_pages_and_assets(self):
        guests = b.parse_guests(SAMPLE)
        b.assign_codes(guests)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            b.build(guests, out)
            self.assertTrue((out / "index.html").is_file())
            self.assertTrue((out / "404.html").is_file())
            self.assertTrue((out / "invite.js").is_file())
            self.assertTrue((out / "art" / "temple.jpg").is_file())
            self.assertEqual(sorted(p.name for p in (out / "i").iterdir()), sorted(g["code"] for g in guests))

    def test_assigning_codes_keeps_the_stay_column(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "guests.csv"
            path.write_text("code,names,events,party,stay\n,Asha,both,2,yes\n,Meena,both,1,\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(b.main(["--guests", str(path), "--assign-codes", "--out", str(Path(folder) / "out")]), 0)
            self.assertEqual([g["stay"] for g in b.parse_guests(path.read_text(encoding="utf-8"))], [True, False])

    def test_build_refuses_rows_without_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(b.GuestListError):
                b.build(b.parse_guests(SAMPLE), Path(folder) / "out")


if __name__ == "__main__":
    unittest.main()
