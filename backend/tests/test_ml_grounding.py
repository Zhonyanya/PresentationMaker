from presentation_ml.grounding import (
    recognize_entities,
    select_page_passages,
    select_source_passages,
)


def test_recognize_explicit_russian_entities():
    source = 'Анна Петрова встретилась с ООО «Вектор» 15 мая 2025 года.'
    assert recognize_entities(source) == [
        ('person', 'Анна Петрова'),
        ('organization', 'ООО «Вектор»'),
        ('date', '15 мая 2025 года'),
    ]


def test_entity_ranking_keeps_source_condition():
    source = (
        'В приложении указаны пункты 1, 2 и 3.\n\n'
        'ООО «Вектор» не согласовало запуск до 15 мая 2025 года.'
    )
    assert select_source_passages(source, limit=1) == [
        'ООО «Вектор» не согласовало запуск до 15 мая 2025 года.',
    ]


def test_pdf_prefers_reported_outcome_over_dates_and_reference_numbers():
    outcome = 'По итогам года охват вырос с 62 до 71 процента.'
    passages = select_page_passages([
        (4, 'В соответствии с приказом от 15 мая 2025 года № 37 и пунктами 1, 2, 3.'),
        (5, outcome),
    ], limit=1)
    assert [(passage.page_number, passage.text) for passage in passages] == [(5, outcome)]

def test_recognize_people_with_two_initials_and_preserve_exact_spelling():
    text = (
        "Лекция И.А. Шумакова по методологии В. П. Беспалько. "
        "Стипендия им. А.С. Макаренко. См. п. 12."
    )
    assert recognize_entities(text) == [
        ("person", "И.А. Шумакова"),
        ("person", "В. П. Беспалько"),
        ("person", "А.С. Макаренко"),
    ]

def test_unquoted_universities_require_a_distinct_name_and_keep_the_case():
    source = (
        "Томский политехнический университет и сотрудники Уральского федерального "
        "университета встретились. Государственный университет региона готовит отчёт. "
        "ООО «Казанский государственный университет» указано в приложении."
    )
    assert recognize_entities(source) == [
        ("organization", "Томский политехнический университет"),
        ("organization", "Уральского федерального университета"),
        ("organization", "ООО «Казанский государственный университет»"),
    ]

def test_known_agency_names_win_over_overlapping_person_candidates():
    text = (
        "Руководитель Росгидромета обсудил доклад с Минобрнауки России. "
        "Федеральная служба по гидрометеорологии и мониторингу окружающей среды "
        "(РОСГИДРОМЕТ) передала материалы. ОКВЭД указан отдельно."
    )
    assert recognize_entities(text) == [
        ("organization", "Росгидромета"),
        ("organization", "Минобрнауки России"),
        ("organization", "Федеральная служба по гидрометеорологии и мониторингу окружающей среды"),
        ("organization", "РОСГИДРОМЕТ"),
    ]
