"""Tests for crm/import_new_leads.py: telling the same restaurant apart from a neighbor or another branch."""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "crm"))
import import_new_leads as inl  # noqa: E402


# Pairs that got in twice on 2026-12-13, because the two sources gave the same address different ZIPs or spellings.
@pytest.mark.parametrize("a, b", [
    (("Kyuramen", "4525 SPRING MOUNTAIN RD"), ("Kyuramen", "4525 Spring Mountain Rd Ste 101-102")),
    (("Chang An LV Kitchen", "5845 SPRING MONTAIN RD"), ("Chang An Kitchen", "5845 Spring Mountain Rd Ste 119")),
    (("French Riviera Bakery", "401 S 6 th ST"), ("French Riviera", "401 S Sixth St")),
    (("Mothership Coffee #7", "1001 S 1ST ST"), ("Mothership Coffee Roasters", "1001 S First St Ste 150")),
    (("Smash And Slice", "6085 S Ft Apache RD"), ("Smash & Slice", "6085 S Fort Apache Rd Ste 180")),
    (("Nacho Daddy - Kitchen", "3040 RIGEL"), ("Nacho Daddy at AREA15", "3040 Rigel Avenue")),
    (("Molly's Tea", "3400 S JONES BLVD STE 20"), ("Molly Vegas INC", "3400 S Jones Blvd")),
    (("El Cantarito", "5006 S MARYLAND PKWY STE 17-18"), ("Cantarito Taqueria Y Karaoke", "5006 S Maryland Pkwy")),
    (("Fiesta Pinolera Restaurant", "901 N Pecos RD"), ("Fiesta Pinolera Restaurant", "941 North Pecos Road")),
])
def test_same_place(a, b):
    assert inl.same_place(*a, *b)


@pytest.mark.parametrize("a, b", [
    (("Shang Artisan Noodle", "6491 N DURANGO DR"), ("Shang Artisan Noodle", "4983 W Flamingo Rd")),       # another branch
    (("China Mama Henderson", "10960 S Eastern Ave"), ("Carrot & Daikon Banh Mi-Henderson", "10960 S Eastern Ave")),   # neighbors
    (("Tender Mercy", "E Windmill Ln Ste 110"), ("Tender Mercy", "E Windmill Ln Ste 110")),               # no number: matched by name elsewhere
])
def test_not_the_same_place(a, b):
    assert not inl.same_place(*a, *b)


def test_the_strip_is_left_out_but_the_rest_of_the_boulevard_is_not():
    assert inl.on_the_strip("3200 S LAS VEGAS STE 3140") and inl.on_the_strip("3663 S Las Vegas Blvd")
    assert not inl.on_the_strip("9151 S LAS VEGAS BLVD")
    assert not inl.on_the_strip("3278 N LAS VEGAS BLVD") and not inl.on_the_strip("3278 Las Vegas Blvd N")


def test_name_leaves_out_research_notes():
    assert inl.tidy("Signora Pizza (brick and mortar)") == "Signora Pizza"
    assert inl.tidy("ZIPPY'S - RESTAURANT") == "Zippy's"


@pytest.mark.parametrize("signal, expected", [
    ("recently opened: opened late Oct 2026", (date(2026, 10, 1), False)),
    ("recently opened: 2026-11-12", (date(2026, 11, 12), False)),
    ("planned: early 2027", (None, True)),
    ("new health permit: first inspection 2026-05-13", (date(2026, 5, 13), False)),
    ("recently opened: summer 2026", (None, False)),
])
def test_opening_signal(signal, expected):
    assert inl.opening_signal(signal) == expected
