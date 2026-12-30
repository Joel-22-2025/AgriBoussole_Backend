from prompt_builder import build_prompt


def test_prompt_promotes_boussole_without_sql() -> None:
    """Le prompt positionne Boussole comme conseillère, sans sortie SQL."""
    messages = build_prompt(
        {
            "user_query": "Comment structurer mon projet ?",
            "schema_text": "TABLE: accounts_user\n  COLONNES: id, email",
            "available_tables": ["accounts_user"],
        }
    )

    system = messages[0]["content"]
    assert messages[0]["role"] == "system"
    assert messages[1] == {
        "role": "user",
        "content": "Question de l'utilisateur : Comment structurer mon projet ?",
    }
    assert "Boussole" in system
    assert "Ne montre jamais de requête SQL" in system
    assert "Génère d'abord une requête SQL" not in system
    assert "```sql" not in system
    assert "simple salut" in system


def test_prompt_adapts_to_saei_role() -> None:
    """Le prompt aide les SAEI à concevoir formations et accompagnements."""
    messages = build_prompt(
        {
            "user_query": "Aide-moi à élaborer une formation.",
            "schema_text": "TABLE: structures_structure\n  COLONNES: id, nom",
            "available_tables": ["structures_structure"],
        },
        role="SAEI",
    )

    system = messages[0]["content"]
    assert "structure d'accompagnement (SAEI)" in system
    assert "formation ou un module pédagogique" in system
    assert "suivi des entrepreneurs" in system


def test_prompt_uses_selected_language() -> None:
    """Le prompt demande une réponse dans la langue choisie par l'utilisateur."""
    messages = build_prompt(
        {
            "user_query": "Salut",
            "schema_text": "TABLE: accounts_user\n  COLONNES: id, email",
            "available_tables": ["accounts_user"],
        },
        locale="wo",
    )

    assert "Réponds toujours en wolof" in messages[0]["content"]


def test_prompt_includes_usage_guide_for_each_role() -> None:
    """Boussole reçoit le guide d'utilisation propre au rôle, sans celui des autres."""
    context = {
        "user_query": "Où je trouve mes candidatures ?",
        "schema_text": "TABLE: accounts_user\n  COLONNES: id, email",
        "available_tables": ["accounts_user"],
    }

    entrepreneur = build_prompt(context, role="ENTREPRENEUR")[0]["content"]
    saei = build_prompt(context, role="SAEI")[0]["content"]
    admin = build_prompt(context, role="ADMIN")[0]["content"]

    for system in (entrepreneur, saei, admin):
        assert "GUIDE D'UTILISATION" in system
        assert "N'invente jamais un menu" in system
        assert "bouton globe" in system

    assert "Refaire le quiz" in entrepreneur
    assert "Studio de contenu" not in entrepreneur
    assert "Studio de contenu" in saei
    assert "Candidatures reçues" in saei
    assert "Demandes SAEI" in admin
    assert "Refaire le quiz" not in admin
