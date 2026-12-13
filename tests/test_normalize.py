from odoo2isardvdi.normalize import (dni_is_valid, normalize_dni, normalize_name,
                                  safe_folder_name, suggest_group_name)


def test_names():
    assert normalize_name("aINHOA  ETXEBERRIA alkorta") == "Ainhoa Etxeberria Alkorta"
    assert normalize_name("jose-mari ibáñez") == "Jose-Mari Ibáñez"
    assert normalize_name("MIREN o'neill") == "Miren O'Neill"


def test_dni():
    assert normalize_dni(" 12.345.678-Z") == "12345678z"
    assert dni_is_valid("12345678z")
    assert not dni_is_valid("12345678a")
    assert dni_is_valid("x1234567l")


def test_group_name():
    assert suggest_group_name("Docker oinarriak 2027-03", 15) == "27-03-docker"
    assert len(suggest_group_name("Un nombre de curso larguísimo 2026-03", 20)) <= 20


def test_folder():
    assert safe_folder_name("Docker oinarriak 2027-03") == "Docker oinarriak 2027-03"
    assert safe_folder_name("A/B: C") == "A_B_ C"


def test_particles():
    assert normalize_name("MARÍA DEL CARMEN") == "María del Carmen"
    assert normalize_name("de la fuente ruiz", capitalize_first=False) == "de la Fuente Ruiz"
    assert normalize_name("ortega y gasset", capitalize_first=False) == "Ortega y Gasset"
    assert normalize_name("DE LA FUENTE") == "De la Fuente"
