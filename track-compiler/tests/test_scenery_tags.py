from track_compiler.scenery import _landmark_style, _ring_to_enu


def test_landmark_is_the_feature_not_the_nearby_district():
    for cls, sub, name in [
        ('hospital', 'clinic', 'Disneyland Baby Care Center'),
        ('bus', 'bus_station', 'Disneyland Resort Main Transportation Center'),
        ('lodging', 'hotel', 'Travelodge Anaheim on Disneyland Drive'),
        ('attraction', 'attraction', 'Disneyland Fire Department'),
        ('theme_park', 'theme_park', 'Disneyland'),
        ('harbor', 'dock', 'Boat storage'),
        ('place_of_worship', 'jewish', 'Synagogue'),
        ('castle', 'ruins', 'Ruins'),
    ]:
        assert _landmark_style(cls, sub, name) is None
    assert _landmark_style('attraction', 'attraction', 'Sleeping Beauty Castle')[0] == 'castle'
    assert _landmark_style('harbor', 'marina', 'Port Hercules')[0] == 'marina'
    assert _landmark_style('attraction', 'attraction', 'Space Mountain')[0] == 'coaster'


def test_two_point_cross_streets_are_lines_not_degenerate_polygons():
    points = _ring_to_enu([[0, 0], [10, 0]], 0, 0, 1, 4096, 0, 0, 1, 1)
    assert points.shape == (2, 2)
    assert points[0, 0] < points[1, 0]
