from @{pkg} import about


def test_about_names_the_project():
    assert about() == "@{dist} 0.1.0"
