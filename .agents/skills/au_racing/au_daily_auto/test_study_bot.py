import importlib.util
from pathlib import Path


def test_study_dispatch_authenticates_sender(monkeypatch, tmp_path):
    path = Path(__file__).with_name('au_telegram_bot.py')
    spec = importlib.util.spec_from_file_location('study_bot_test', path)
    bot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bot)
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', '123')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'test')
    monkeypatch.setattr(bot, 'load_offset', lambda: 0)
    monkeypatch.setattr(bot, 'save_offset', lambda value: None)
    sent = []
    messages = [
        {'chat': {'id': 123, 'type': 'private'}, 'from': {'id': 999}, 'text': '/study yes H-1234567890abcdef'},
        {'chat': {'id': 123, 'type': 'group'}, 'from': {'id': 123}, 'text': '/study yes H-1234567890abcdef'},
        {'chat': {'id': 123, 'type': 'private'}, 'from': {'id': 123}, 'text': '/study yes H-1234567890abcdef'},
    ]
    def api(method, **kwargs):
        if method == 'getUpdates':
            return {'ok': True, 'result': [{'update_id': i, 'message': m} for i, m in enumerate(messages)]}
        sent.append(kwargs)
    monkeypatch.setattr(bot, 'api', api)
    skills = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(skills))
    from shared_wong_choi import learning_decisions
    calls = []
    monkeypatch.setattr(learning_decisions, 'decide', lambda *args, **kw: calls.append((args, kw)) or {'action': 'yes'})
    assert bot.main() == 0
    assert len(calls) == len(sent) == 1
    assert calls[0][1]['actor'] == bot.AUTHORISED_TELEGRAM_ACTOR


def test_study_buttons_are_private_and_checked(tmp_path, monkeypatch):
    path = Path(__file__).with_name('au_telegram_bot.py')
    spec = importlib.util.spec_from_file_location('button_test', path)
    bot = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bot)
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_CHAT', '123')
    monkeypatch.setenv('WC_NOTIFY_TELEGRAM_TOKEN', 'test')
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.syspath_prepend(str(path.parents[2]))
    from shared_wong_choi import learning_decisions, research_update_worker
    calls, sent, launches = [], [], []
    monkeypatch.setattr(bot, 'api', lambda method, **kw: sent.append((method, kw)))
    monkeypatch.setattr(learning_decisions, 'decide_button',
                        lambda *a, **kw: calls.append((a, kw)) or {'action': 'yes', 'title': 'Study'})
    monkeypatch.setattr(research_update_worker, 'launch', lambda *a, **kw: launches.append((a, kw)))
    msg = {'chat': {'id': 123, 'type': 'private'}, 'from': {'is_bot': True}}
    query = {'id': 'x', 'from': {'id': 123}, 'message': msg, 'data': 'study:yes:' + 'a' * 40}
    for q in ({**query, 'from': {'id': 124}}, {**query, 'from': {'id': 123, 'is_bot': True}},
              {**query, 'message': {**msg, 'chat': {'type': 'group', 'id': 123}}},
              {**query, 'message': {**msg, 'from': {}}}, {**query, 'message': None},
              {**query, 'data': 'study:yes:;echo'}, {**query, 'data': []}):
        assert not bot._study_callback(q, '123')
    assert not (calls or sent or launches)
    assert bot._study_callback(query, '123')
    assert len(calls) == len(launches) == 1
    assert calls[0][1]['actor'] == bot.AUTHORISED_TELEGRAM_ACTOR
    assert [m for m, _ in sent] == ['answerCallbackQuery', 'sendMessage']
    assert sent[-1][1]['chat_id'] == '123' and '已接受' in sent[-1][1]['text']
