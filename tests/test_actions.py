from telebot.agent.actions import Action, ActionProposal, parse_action


def test_explicit_reply():
    assert parse_action({"action": "REPLY"}) == ActionProposal(Action.REPLY)


def test_valid_reaction():
    assert parse_action({"action": "REACT", "reaction": "👍"}) == ActionProposal(Action.REACT, "👍")


def test_legacy_boolean():
    assert parse_action({"should_respond": True}).action is Action.REPLY
    assert parse_action({"should_respond": False}).action is Action.IGNORE
    assert parse_action({"should_respond": "false"}).action is Action.IGNORE
    assert parse_action({"should_respond": 1}).action is Action.IGNORE


def test_fail_closed():
    for value in (
        None,
        [],
        {},
        {"action": []},
        {"action": "SEND_DM"},
        {"action": "REACT"},
        {"action": "REACT", "reaction": []},
        {"action": "REACT", "reaction": "🤬"},
        {"action": "IGNORE", "should_respond": True},
    ):
        assert parse_action(value) == ActionProposal(Action.IGNORE)
