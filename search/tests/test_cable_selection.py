from searchapp.cable_selection import CableSelection


def test_connector_direction_units_and_spoken_lengths():
    for query in ("кабель DisplayPort-HDMI 1,5 м", "шнур DisplayPort на HDMI длиной 150 см"):
        item = CableSelection.match(query)
        assert (item.input_name, item.output_name, item.length_mm) == ("DisplayPort", "HDMI", 1500)
    cable = CableSelection.match("кабель VGA длиной два метра")
    assert cable.output_name == cable.input_name == "VGA" and cable.length_mm == 2000


def test_unparsed_qualifications_stay_with_the_full_search():
    for query in ("кабель HDMI без оплётки 3 м", "кабель USB-A 3", "кабель HDMI 5 м от Hama"):
        assert CableSelection.match(query) is None
