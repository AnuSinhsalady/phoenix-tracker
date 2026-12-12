"""crm/import_owners.py: turning the city's owner rows into a display name and a safe greeting."""
import import_owners as io_


def test_last_comma_first_is_flipped_and_greeted():
    assert io_.person_name("DIAZ, ALEJANDRO JOSE") == ("Alejandro Jose Diaz", "Alejandro")
    assert io_.person_name("McDonald, ronald") == ("Ronald McDonald", "Ronald")


def test_mixed_case_reads_as_first_last():
    assert io_.person_name("Aaron Lee") == ("Aaron Lee", "Aaron")
    assert io_.person_name("Maria de la Cruz") == ("Maria de la Cruz", "Maria")


def test_all_caps_or_all_lower_without_comma_is_not_greeted():
    # 'PETRO LOPEZ' could be Petro Lopez or Lopez Petro: show the name, but don't risk 'Hi Lopez'.
    assert io_.person_name("PETRO LOPEZ") == ("Petro Lopez", None)
    assert io_.person_name("tsatsral erdenebileg") == ("Tsatsral Erdenebileg", None)


def test_companies_numbers_and_single_words_are_not_people():
    for raw in ["May May's Matcha LLC", "Lopez Foods Inc", "ABC Restaurant Group", "Smith Family Trust", "7 Eleven", "Madonna", ""]:
        assert io_.person_name(raw) is None


def test_two_people_or_initials_are_shown_but_not_greeted():
    assert io_.person_name("John & Mary Smith") == ("John & Mary Smith", None)
    assert io_.person_name("J. Smith")[1] is None


def test_owner_fields_picks_the_owner_first_and_keeps_the_company():
    f = io_.owner_fields(["Edith Quinones - PRIMARY", "May May's Matcha LLC - LLC", "Jose Lopez - Member", "Maliya Hawkins - Owner"])
    assert f["owner_names"] == "Maliya Hawkins (Owner), Jose Lopez (Member), Edith Quinones"
    assert f["owner_first"] == "Maliya"
    assert f["owner_entity"] == "May May's Matcha LLC"


def test_owner_fields_skips_an_unclear_first_name_and_uses_the_next_clear_one():
    f = io_.owner_fields(["PETRO LOPEZ - Owner", "Aaron Lee - Member"])
    assert f["owner_names"] == "Petro Lopez (Owner), Aaron Lee (Member)"
    assert f["owner_first"] == "Aaron"


def test_owner_fields_with_only_a_company_has_no_person():
    f = io_.owner_fields(["Lopez Foods LLC - LLC"])
    assert (f["owner_names"], f["owner_first"]) == (None, None) and f["owner_entity"]
