"""Tests de l'assistant IA intégré (boucle d'outils simulée — pas d'appel réseau)."""
import os, json, sys
os.environ['FLASK_DEBUG'] = '1'
os.environ['GROQ_API_KEY'] = 'test-key-fake'

import app as A
_REAL_AI_CHAT_MESSAGES = A._ai_chat_messages

A.app.config['WTF_CSRF_ENABLED'] = False
A.app.config['TESTING'] = True
client = A.app.test_client()

ok = 0
def check(cond, label):
    global ok
    print(('  ✅ ' if cond else '  ❌ ') + label)
    if not cond:
        sys.exit('ECHEC: ' + label)
    ok += 1

# ── 1. Login admin ──
r = client.post('/login', data={'email': 'admin@imagine-events.com', 'password': 'admin123'})
check(r.status_code in (302, 200), 'login admin')

# ── 2. Page /assistant ──
r = client.get('/assistant')
check(r.status_code == 200, 'GET /assistant -> 200')
html = r.data.decode('utf-8')
check('Assistant IA' in html, 'titre présent')
check('agForm' in html and 'agMsgs' in html, 'markup du chat présent')
base_html = open('templates/base.html', encoding='utf-8').read()
check('smart_toy' in base_html, 'lien sidebar présent')
check(base_html.find('assistant_page') < base_html.find('Stock &amp; matériel'),
      'lien assistant EN HAUT de la sidebar (pas dans Administration)')

# ── 3. Outils disponibles (admin = tout) ──
with A.app.test_request_context('/assistant'):
    from flask_login import login_user
    admin = A.User.query.filter_by(email='admin@imagine-events.com').first()
    login_user(admin)
    names = [t['name'] for t in A._agent_tool_catalog()]
    check(len(names) == 32, f'admin: 32 outils (obtenu {len(names)})')
    check({'create_equipment', 'update_equipment', 'save_client', 'update_event', 'assign_event_staff', 'save_event_task', 'save_material_order', 'save_kit', 'save_kit_item', 'list_material_orders', 'list_kits', 'get_event_tasks', 'search_staff', 'list_categories', 'create_category', 'toggle_event_task'} <= set(names), 'outils métier étendus exposés')
    check('create_event' in names and 'create_borrow' in names, 'actions présentes pour admin')
    check('get_db_structure' in names and 'query_table' in names, 'admin: outils base de données présents')

# ── 3bis. Outils technique : structure + lecture de table ──
with A.app.app_context():
    res = A._tool_get_db_structure({})
    tnames = [l.split('TABLE ')[1].split(' —')[0] for l in res['structure']]
    check(res['ok'] and 'equipment' in tnames and 'users' in tnames,
          f'structure: tables métier + techniques ({res["nb_tables"]} tables)')
    eq_line = next(l for l in res['structure'] if l.startswith('TABLE equipment '))
    check('name:' in eq_line and 'ligne(s)' in eq_line, 'structure: colonnes/types + tailles')
    check('password' not in eq_line, 'structure: password exclu')
    one = A._tool_get_db_structure({'table': 'borrows'})
    check(one['ok'] and one['nb_tables'] == 1 and 'quantity' in one['structure'][0],
          "structure: détail d'une seule table")
    q = A._tool_query_table({'table': 'users', 'limit': 5})
    check(not q['ok'], 'query_table: table users refusée par liste blanche')
    q = A._tool_query_table({'table': 'equipment', 'limit': 5})
    check(q['ok'] and q['table'] == 'equipment', 'query_table: table métier autorisée')
    check(not A._tool_query_table({'table': 'app_settings'})['ok'], 'query_table: secrets applicatifs interdits')

# ── 4. Sans clé API -> 503 clair ──
key = os.environ.pop('GROQ_API_KEY')
r = client.post('/api/ai/agent', json={'message': 'salut'})
check(r.status_code == 503 and 'GROQ_API_KEY' in r.get_json().get('error', ''), '503 + message de config sans clé')
os.environ['GROQ_API_KEY'] = key

# ── 5. Boucle d'outils simulée : recherche + création d'événement ──
# Données de test : un article de depot si la base est vide
with A.app.app_context():
    if A.Equipment.query.count() == 0:
        cat = A.Category(name='Mobilier', icon='🛋️')
        A.db.session.add(cat)
        A.db.session.flush()
        A.db.session.add(A.Equipment(name='Chaises pliantes', category_id=cat.id,
                                     total_quantity=20, available_quantity=20))
        A.db.session.commit()
A._agent_rate.clear()
calls = []
def fake_chat(messages, temperature=0.2):
    calls.append([dict(m) for m in messages])  # instantane : msgs est mutable
    if len(calls) == 1:
        return json.dumps({'tool': 'search_equipment', 'params': {'query': 'chaise'}})
    if len(calls) == 2:
        return json.dumps({'tool': 'create_event', 'params': {
            'title': 'Soirée Test Agent', 'event_date': '2026-12-25',
            'start_time': '20:00', 'end_time': '23:00', 'location': 'Lac 2'}})
    return json.dumps({'reply': "J'ai cherché les chaises et créé l'événement du 25/12."})
A._ai_chat_messages = fake_chat

r = client.post('/api/ai/agent', json={'message': 'crée un événement le 25 décembre'})
d = r.get_json()
check(r.status_code == 200, 'POST /api/ai/agent -> 200')
check(len(d.get('steps', [])) == 1, f"1 étape outil exécutée (obtenu {d.get('steps')})")
check(d.get('steps', [{}])[0].get('tool') == 'search_equipment', 'étape 1 = search_equipment')
check(d.get('pending_action', {}).get('tool') == 'create_event', 'création proposée à confirmation')
check('confirmation' in d.get('reply', ''), 'demande explicite de confirmation')
confirm = client.post('/api/ai/agent/confirm', json={'token': d['pending_action']['token']})
check(confirm.status_code == 200, 'confirmation d’événement acceptée')
with A.app.app_context():
    evt = A.Event.query.filter_by(title='Soirée Test Agent').first()
check(evt is not None, 'événement créé uniquement après confirmation')
check(evt and evt.location == 'Lac 2', 'champs de l\'événement corrects')
# le system prompt contenait bien le catalogue d'outils
sysmsg = calls[0][0]['content']
check('create_event' in sysmsg and 'PROTOCOLE' in sysmsg, 'prompt system = catalogue + protocole')
# l'historique a bien été rejoué (le 2e appel contient le résultat de l'outil)
second_tools = [m['content'] for m in calls[1] if 'RÉSULTAT DE L\'OUTIL' in m['content']]
check(len(second_tools) == 1 and 'search_equipment' in second_tools[0] and '"ok"' in second_tools[0],
      'résultat outil (recherche) injecté dans la 2e requête')

# ── 6. Emprunt simulé via l'agent ──
with A.app.app_context():
    eq = A.Equipment.query.filter(A.Equipment.available_quantity > 0).first()
check(eq is not None, 'un matériel disponible en base')
from datetime import date, timedelta
ret = (date(2026, 12, 21) + timedelta(days=5)).isoformat()
btool_calls = []
def fake_chat2(messages, temperature=0.2):
    btool_calls.append(messages)
    if len(btool_calls) == 1:
        return json.dumps({'tool': 'create_borrow', 'params': {
            'equipment_id': eq.id, 'quantity': 1, 'return_date': ret}})
    return json.dumps({'reply': f'{eq.name} emprunté avec succès, retour le {ret}.'})
A._ai_chat_messages = fake_chat2
r = client.post('/api/ai/agent', json={'message': f'emprunte {eq.name} 5 jours'})
d = r.get_json()
check(r.status_code == 200 and d.get('pending_action', {}).get('tool') == 'create_borrow', 'emprunt proposé à confirmation')
confirm = client.post('/api/ai/agent/confirm', json={'token': d['pending_action']['token']})
with A.app.app_context():
    b = A.Borrow.query.filter_by(equipment_id=eq.id).order_by(A.Borrow.id.desc()).first()
check(confirm.status_code == 200, 'confirmation d’emprunt acceptée')
check(b is not None and b.status == 'active', 'emprunt créé après confirmation')
# 2e appel : le modèle renvoie une reply finale
def fake_chat3(messages, temperature=0.2):
    return json.dumps({'reply': f'{eq.name} est emprunté, retour le {ret}.'})
A._ai_chat_messages = fake_chat3
r = client.post('/api/ai/agent', json={'message': 'confirme'})
check(r.status_code == 200 and 'emprunté' in r.get_json().get('reply', ''), 'réponse finale après action')

# ── 7. Permissions : le Staff ne voit PAS les actions de planning ──
A._agent_rate.clear()
r = client.get('/logout')
r = client.post('/login', data={'email': 'staff@imagine-events.com', 'password': 'staff123'})
with A.app.test_request_context('/assistant'):
    from flask_login import login_user
    staff = A.User.query.filter_by(email='staff@imagine-events.com').first()
    login_user(staff)
    names = [t['name'] for t in A._agent_tool_catalog()]
    check('create_borrow' in names and 'return_borrow' in names, 'staff: outils emprunt/retour')
    check('create_event' not in names and 'get_stats' not in names, 'staff: pas de create_event/get_stats')
    check('get_db_structure' not in names and 'query_table' not in names
          and 'get_activity_logs' not in names, 'staff: pas d\'accès base technique')
    check(not {'create_equipment', 'update_equipment', 'save_client', 'update_event',
               'assign_event_staff', 'save_event_task', 'save_material_order', 'save_kit',
               'save_kit_item', 'create_category'} & set(names),
          'staff: nouveaux outils d’écriture filtrés par permissions')
# l'agent tente create_event avec un Staff -> refusé, jamais exécuté
with A.app.app_context():
    n_events_before = A.Event.query.count()
attempts = []
def fake_staff(messages, temperature=0.2):
    attempts.append(messages)
    if len(attempts) == 1:
        return json.dumps({'tool': 'create_event', 'params': {'title': 'HACK', 'event_date': '2026-12-30'}})
    return json.dumps({'reply': "Je n'ai pas la permission de créer des événements avec ton compte."})
A._ai_chat_messages = fake_staff
A._agent_rate.clear()
r = client.post('/api/ai/agent', json={'message': 'crée un événement'})
d = r.get_json()
check(r.status_code == 200, 'staff: requête acceptée')
check(d.get('steps') == [], 'staff: aucune étape outil exécutée')
with A.app.app_context():
    n_events_after = A.Event.query.count()
check(n_events_after == n_events_before, 'staff: aucun événement créé (permission bloquée)')
check('inconnu ou non autorisé' in attempts[1][-1]['content'], 'modèle a été corrigé dans la boucle')

# Confirmation token invalide refusé sans exécution et API non authentifiée en JSON.
A._agent_rate.clear()
r = client.post('/api/ai/agent/confirm', json={'token': 'bad-token'})
check(r.status_code == 400, 'confirmation avec jeton invalide refusée')
client.get('/logout')
r = client.post('/api/ai/agent', json={'message': 'bonjour'}, follow_redirects=True)
check(r.status_code == 401 and r.is_json, 'session expirée: API répond JSON 401')
client.post('/login', data={'email': 'admin@imagine-events.com', 'password': 'admin123'})

# ── 8. Rate-limit ──
A._agent_rate.clear()
A._ai_chat_messages = lambda m, temperature=0.2: json.dumps({'reply': 'ok'})
last = None
for i in range(12):
    last = client.post('/api/ai/agent', json={'message': f'msg {i}'})
check(last.status_code == 429, f'12e message en 429 (obtenu {last.status_code})')

# ── 9. Compte EN ATTENTE : rien du tout (ni page, ni API) ──
with A.app.app_context():
    if not A.User.query.filter_by(email='pending@imagine-events.com').first():
        role_att = A.CustomRole.query.filter_by(name='En attente').first()
        u = A.User(email='pending@imagine-events.com', full_name='Pierre Enattente',
                   role_id=role_att.id)
        u.set_password('pass1234')
        A.db.session.add(u)
        A.db.session.commit()
A._agent_rate.clear()
client.get('/logout')
client.post('/login', data={'email': 'pending@imagine-events.com', 'password': 'pass1234'})
r = client.get('/assistant', follow_redirects=False)
check(r.status_code == 302 and '/dashboard' in r.headers.get('Location', ''),
      'pending: /assistant redirigé (bloqué)')
r = client.post('/api/ai/agent', json={'message': 'salut'})
check(r.status_code == 403, 'pending: API 403 (bloqué)')

# ── 10. Personnalisation : le nom du compte est dans le prompt ET la page ──
A._agent_rate.clear()
client.get('/logout')
client.post('/login', data={'email': 'staff@imagine-events.com', 'password': 'staff123'})
captured_sys = []
def fake_name(messages, temperature=0.2):
    captured_sys.append(messages[0]['content'])
    return json.dumps({'reply': 'ok'})
A._ai_chat_messages = fake_name
r = client.post('/api/ai/agent', json={'message': 'bonjour'})
check(r.status_code == 200, 'staff: échange accepté')
sysp = captured_sys[0] if captured_sys else ''
check('Equipe Logistique' in sysp, 'prompt IA: nom complet du compte')
check('prénom : Equipe' in sysp, 'prompt IA: prénom à utiliser')
check('PERSONNALISATION' in sysp and '« Equipe »' in sysp,
      'prompt IA: instruction d’appeler par prénom')
html = client.get('/assistant').data.decode('utf-8')
check('AG_FIRST = "Equipe"' in html, 'page: prénom injecté pour le message d’accueil')
check('Equipe Logistique' in html and 'Staff' in html, 'page: nom + rôle affichés dans l’en-tête')

# ── 11. Anti-faux : une liste de matériel SANS appel d'outil est rejetée ──
A._agent_rate.clear()
fake_calls = []
def fake_invented(messages, temperature=0.2):
    fake_calls.append([dict(m) for m in messages])
    if len(fake_calls) == 1:
        # reponse hallucinee : liens fiches + quantites, AUCUN outil appele
        return json.dumps({'reply': '\n'.join(
            f'- Enceintes JBL EON {i} — 2 unités (/equipment/{i})' for i in range(1, 8))})
    return json.dumps({'reply': 'Voici la vraie liste : rien en base pour cet exemple.'})
A._ai_chat_messages = fake_invented
r = client.post('/api/ai/agent', json={'message': 'liste tout le materiel'})
d = r.get_json()
check(r.status_code == 200, 'anti-faux: 200')
check(len(fake_calls) == 2, f'anti-faux: modele relance une 2e fois ({len(fake_calls)} appels)')
check('RÈGLE NON RESPECTÉE' in fake_calls[1][-1]['content'], 'anti-faux: correction injectée au modèle')
check('vraie liste' in d.get('reply', ''), 'anti-faux: réponse finale = 2e appel (base)')

# ── 12. Synchro serveur : l'historique voyage avec le compte ──
r = client.get('/assistant')
check('vraie liste' in r.data.decode('utf-8'), 'sync: reponse visible au rechargement (meme appareil)')
other = A.app.test_client()  # « 2e appareil » : nouveau navigateur, meme compte
other.post('/login', data={'email': 'staff@imagine-events.com', 'password': 'staff123'})
r2 = other.get('/assistant')
check('vraie liste' in r2.data.decode('utf-8'), 'sync: visible depuis un 2e appareil')
with A.app.app_context():
    staff_row = A.User.query.filter_by(email='staff@imagine-events.com').first()
    n_chat = A.ChatMessage.query.filter_by(user_id=staff_row.id).count()
check(n_chat >= 4, f'sync: messages persistés en base ({n_chat})')

# ── 13. Garde-fou 1 GB : plafond CHAT_KEEP par utilisateur ──
with A.app.app_context():
    staff_row = A.User.query.filter_by(email='staff@imagine-events.com').first()
    for i in range(105):
        A.db.session.add(A.ChatMessage(user_id=staff_row.id, role='user', content=f'ancien {i}'))
    A.db.session.commit()
    A._chat_save(staff_row.id, 'assistant', 'test plafond', cap=100)
    n_after = A.ChatMessage.query.filter_by(user_id=staff_row.id).count()
check(n_after == A.CHAT_KEEP, f'plafond: {n_after} messages en base (attendu {A.CHAT_KEEP})')

# ── 14. search_equipment : limite 100 pour tout lister avec les vraies donnees ──
with A.app.app_context():
    res100 = A._tool_search_equipment({'query': '', 'limit': 999})
check(res100['ok'] and res100['count'] <= 100, 'search: limite appliquée (≤100)')
with A.app.test_request_context('/assistant'):
    from flask_login import login_user
    admin_u = A.User.query.filter_by(email='admin@imagine-events.com').first()
    login_user(admin_u)
    scat = {t['name']: t for t in A._agent_tool_catalog()}
check('1-100' in scat['search_equipment']['params'], 'search: limite 100 annoncée au modèle')

# ── 15. Le PASSÉ : get_schedule period 'past' voit les événements passés ──
with A.app.app_context():
    # evenement dans la fenetre des 90 jours (sinon hors perimetre 'past')
    target = A.today_tn() - timedelta(days=30)
    ev_past = A.Event.query.filter_by(title='Vrai Événement Passé').first()
    if not ev_past:
        ev_past = A.Event(title='Vrai Événement Passé', event_date=target,
                          end_date=target, start_time='10:00', end_time='18:00')
        A.db.session.add(ev_past)
    else:
        ev_past.event_date = target
        ev_past.end_date = target
    A.db.session.commit()
    res_past = A._tool_get_schedule({'period': 'past'})
    res_up = A._tool_get_schedule({})
check(res_past['ok'] and any(i['title'] == 'Vrai Événement Passé' for i in res_past['items']),
      'passé: period=past voit les événements passés')
check(not any(i['title'] == 'Vrai Événement Passé' for i in res_up['items']),
      'passé: défaut upcoming n affiche que l\'avenir')
check('PASSÉ' in res_past['period'], 'passé: période marquée PASSÉ')

# ── 16. Historique des actions : get_activity_logs lit le passé ──
with A.app.app_context():
    A.db.session.add(A.ActivityLog(action='test_pass', description='Action de test historique',
                                   timestamp=A.tunisia_now()))
    A.db.session.commit()
    res_log = A._tool_get_activity_logs({'days': 30})
check(res_log['ok'] and any(i['action'] == 'test_pass' for i in res_log['items']),
      'historique: get_activity_logs lit les actions passées')
with A.app.test_request_context('/assistant'):
    from flask_login import login_user
    admin_u2 = A.User.query.filter_by(email='admin@imagine-events.com').first()
    login_user(admin_u2)
    scat2 = {t['name']: t for t in A._agent_tool_catalog()}
check('get_activity_logs' in scat2 and 'past' in scat2['get_schedule']['params'],
      'catalogue: outil historique + period past annoncés')

# ── 17. Anti-faux ÉVÉNEMENTS : liste datée sans outil rejetée, outil forcé ──
A._agent_rate.clear()
fake_ev = []
def fake_events(messages, temperature=0.2):
    fake_ev.append([dict(m) for m in messages])
    if len(fake_ev) == 1:
        return json.dumps({'reply': "Les événements passés :\n"
                                     "- Gala de fin d'année — 31/12/2026\n"
                                     "- Lancement produit TechCorp — 10/01/2027\n"
                                     "- Séminaire annuel Groupe El Mansour — 20/01/2027"})
    if len(fake_ev) == 2:
        return json.dumps({'tool': 'get_schedule', 'params': {'period': 'past'}})
    return json.dumps({'reply': "L'événement « Vrai Événement Passé » a eu lieu le 22/11/2026."})
A._ai_chat_messages = fake_events
r = client.post('/api/ai/agent', json={'message': 'quels événements ont eu lieu ces derniers mois ?'})
d = r.get_json()
check(r.status_code == 200, 'anti-faux evt: 200')
check(len(fake_ev) == 3, f'anti-faux evt: rejet + outil + réponse ({len(fake_ev)} appels)')
check('RÈGLE NON RESPECTÉE' in fake_ev[1][-1]['content'], 'anti-faux evt: correction injectée')
check(d.get('steps') and d['steps'][0]['tool'] == 'get_schedule', 'anti-faux evt: get_schedule exécuté')
check('Vrai Événement Passé' in d.get('reply', ''), 'anti-faux evt: réponse finale basée outil')

# ── 18. Anti-mensonge : « c'est fait » sans outil d'action réussi ──
A._agent_rate.clear()
client.get('/logout')
client.post('/login', data={'email': 'admin@imagine-events.com', 'password': 'admin123'})
fake_lie = []
def fake_liar(messages, temperature=0.2):
    fake_lie.append([dict(m) for m in messages])
    if len(fake_lie) == 1:
        return json.dumps({'reply': "C'est fait ✅ — l'événement a bien été créé dans ton planning."})
    if len(fake_lie) == 2:
        return json.dumps({'tool': 'create_event', 'params': {'title': 'Réunion Test AntiMensonge',
                                                             'event_date': '2026-12-28',
                                                             'start_time': '09:00', 'end_time': '11:00'}})
    return json.dumps({'reply': "Événement « Réunion Test AntiMensonge » créé le 28/12/2026 (09:00 → 11:00)."})
A._ai_chat_messages = fake_liar
r = client.post('/api/ai/agent', json={'message': 'crée un événement réunion le 28 décembre'})
d = r.get_json()
check(r.status_code == 200, 'anti-mensonge: 200')
check(len(fake_lie) == 2, f"anti-mensonge: 'c'est fait' rejeté, outil forcé ({len(fake_lie)} appels)")
check('action réussie' in fake_lie[1][-1]['content'], 'anti-mensonge: correction action injectée')
check(d.get('pending_action', {}).get('tool') == 'create_event', 'action réelle en attente de confirmation')
with A.app.app_context():
    evt_ok = A.Event.query.filter_by(title='Réunion Test AntiMensonge').first()
check(evt_ok is None, 'anti-mensonge: aucun événement créé avant confirmation')
confirmed = client.post('/api/ai/agent/confirm', json={'token': d['pending_action']['token']})
with A.app.app_context():
    evt_ok = A.Event.query.filter_by(title='Réunion Test AntiMensonge').first()
check(confirmed.status_code == 200 and evt_ok is not None, 'anti-mensonge: événement créé après confirmation')

# ── 19. Outil en échec (ok:false) + modèle qui dit quand même « c'est fait » ──
fake_fail = []
def fake_fail_liar(messages, temperature=0.2):
    fake_fail.append([dict(m) for m in messages])
    return json.dumps({'tool': 'create_borrow', 'params': {'equipment_id': 999999,
                                                         'quantity': 5, 'return_date': '2026-12-28'}})
A._ai_chat_messages = fake_fail_liar
A._agent_rate.clear()
r = client.post('/api/ai/agent', json={'message': 'emprunte 5 chaises pour le 28'})
d = r.get_json()
check(r.status_code == 200 and d.get('pending_action', {}).get('tool') == 'create_borrow',
      'action invalide: proposition envoyée en confirmation')
confirmed = client.post('/api/ai/agent/confirm', json={'token': d['pending_action']['token']})
result = confirmed.get_json()
check(confirmed.status_code == 200 and result['steps'][0]['ok'] is False,
      'action invalide: échec réel renvoyé au client')
check('introuvable' in result.get('reply', ''), 'action invalide: erreur réelle visible')
check(len(fake_fail) == 1, 'aucun second appel modèle avant confirmation')

# ── 20. Erreur 404 fournisseur : message actionnable pour le modèle Groq ──
import urllib.error
A._agent_rate.clear()
old_run = A._agent_run
def fail_404(*args, **kwargs):
    raise urllib.error.HTTPError('https://api.groq.com/openai/v1/chat/completions', 404, 'Not Found', {}, None)
A._agent_run = fail_404
r = client.post('/api/ai/agent', json={'message': 'bonjour'})
check(r.status_code == 502 and 'GROQ_MODEL' in r.get_json().get('error', ''),
      '404 Groq expliqué avec la variable de modèle à vérifier')
A._agent_run = old_run

# Erreur 400 Groq sur response_format : réessaie une fois sans JSON mode.
from unittest.mock import patch
http_attempts = []
class _MockAIResponse:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self): return b'{"choices":[{"message":{"content":"{\\"reply\\":\\"ok\\"}"}}]}'
def _mock_provider(req, timeout):
    payload = json.loads(req.data)
    http_attempts.append(payload)
    if len(http_attempts) == 1:
        raise urllib.error.HTTPError(req.full_url, 400, 'Bad Request', {},
                                     __import__('io').BytesIO(b'{"error":{"message":"response_format is not supported"}}'))
    return _MockAIResponse()
old_openai_key = os.environ.pop('OPENAI_API_KEY', None)
old_ai_chat = A._ai_chat_messages
A._ai_chat_messages = _REAL_AI_CHAT_MESSAGES
try:
    with A.app.test_request_context('/provider-test'):
        with patch('urllib.request.urlopen', _mock_provider):
            fallback_reply = A._ai_chat_messages([{'role':'system','content':'JSON'}, {'role':'user','content':'test'}])
finally:
    A._ai_chat_messages = old_ai_chat
    if old_openai_key is not None: os.environ['OPENAI_API_KEY'] = old_openai_key
check(fallback_reply == '{"reply":"ok"}' and len(http_attempts) == 2,
      '400 response_format: fallback fournisseur sans erreur')
check('response_format' in http_attempts[0] and 'response_format' not in http_attempts[1],
      '400 response_format: seconde requête sans paramètre rejeté')
check(http_attempts[0].get('reasoning_effort') == 'low',
      'GPT-OSS: effort de raisonnement bas pour réduire coût et délai')

# Garde-fou: toute réponse factuelle, y compris « aucun événement », exige une lecture pertinente.
check(A._agent_reply_is_unverified('Aucun événement prévu demain.', [], 'demain quels événements ?'),
      'anti-hallucination: réponse vide sans recherche planning refusée')
# Un outil hors sujet (stats) ne justifie pas une liste inventée.
check(A._agent_reply_is_unverified('1. Enceinte A\n2. Enceinte B\n3. Enceinte C',
                                   [{'tool':'get_stats','ok':True}], 'liste le matériel technique'),
      'anti-hallucination: refus d’une liste après un outil hors sujet')
check(not A._agent_reply_is_unverified('1. Enceinte A\n2. Enceinte B\n3. Enceinte C',
                                       [{'tool':'search_equipment','ok':True,'evidence_count':3}], 'liste le matériel technique'),
      'anti-hallucination: recherche matériel est une preuve pertinente')

# Le jour relatif est résolu côté serveur et une réponse « aucun événement » est rejetée si le tool a des lignes.
from datetime import timedelta
with A.app.app_context():
    tomorrow = A.today_tn() + timedelta(days=1)
    evt_tomorrow = A.Event(title='Evenement Demain AntiFaux', event_date=tomorrow,
                           end_date=tomorrow, start_time='10:00', end_time='11:00', status='upcoming')
    A.db.session.add(evt_tomorrow); A.db.session.commit()
A._agent_rate.clear()
fake_tomorrow = []
def _mock_tomorrow(messages, temperature=0.2):
    fake_tomorrow.append([dict(m) for m in messages])
    if len(fake_tomorrow) == 1:
        return json.dumps({'tool':'get_schedule','params':{'period':'past'}})  # volontairement mauvais choix du modèle
    if len(fake_tomorrow) == 2:
        return json.dumps({'reply':'Aucun événement prévu demain.'})
    return json.dumps({'reply':'Demain, Evenement Demain AntiFaux est prévu à 10:00.'})
A._ai_chat_messages = _mock_tomorrow
r = client.post('/api/ai/agent', json={'message':'demain quels sont les évènements ?'})
d = r.get_json()
check(r.status_code == 200 and len(fake_tomorrow) == 3, 'demain: recherche forcée et faux « aucun événement » corrigé')
check('Evenement Demain AntiFaux' in fake_tomorrow[1][-1]['content'], 'demain: résultat d’événement exact injecté')
check(tomorrow.strftime('%d/%m/%Y') in fake_tomorrow[1][-1]['content'], 'demain: date relative résolue avec la date tunisienne')
check('Evenement Demain AntiFaux' in d.get('reply',''), 'demain: réponse finale reflète l’événement réel')

# ── 21. Nouveaux outils de gestion : permission, validation, confirmation et intégrité ──
A._agent_rate.clear()
with A.app.app_context():
    admin_user = A.User.query.filter_by(email='admin@imagine-events.com').first()
    staff_user = A.User.query.filter_by(email='staff@imagine-events.com').first()
    cat = A.Category.query.first()
    evt = A.Event.query.first()
    with A.app.test_request_context('/assistant'):
        from flask_login import login_user
        login_user(admin_user)
        categories, _ = A._agent_exec('list_categories', {})
        check(categories['ok'] and isinstance(categories['categories'], list), 'outil list_categories retourne les catégories')
        staff_search, _ = A._agent_exec('search_staff', {'query': 'staff'})
        check(staff_search['ok'] and isinstance(staff_search['users'], list), 'outil search_staff retourne les membres autorisés')
        created_eq, _ = A._agent_exec('create_equipment', {'name': 'Agent Test Mixer', 'total_quantity': 3,
                                                            'category_id': cat.id if cat else None,
                                                            'location': 'Studio'})
        check(created_eq['ok'] and A.Equipment.query.filter_by(name='Agent Test Mixer').first().available_quantity == 3,
              'outil create_equipment crée fiche + stock cohérent')
        eq_new = A.Equipment.query.filter_by(name='Agent Test Mixer').first()
        updated_eq, _ = A._agent_exec('update_equipment', {'equipment_id': eq_new.id, 'total_quantity': 5})
        check(updated_eq['ok'] and eq_new.available_quantity == 5, 'outil update_equipment ajuste stock')
        client_new, _ = A._agent_exec('save_client', {'name': 'Client Agent Test', 'email': 'agent-test@example.test'})
        check(client_new['ok'] and A.db.session.get(A.Client, client_new['client_id']).email == 'agent-test@example.test',
              'outil save_client crée fiche client')
        if evt:
            event_update, _ = A._agent_exec('update_event', {'event_id': evt.id, 'location': 'Lieu Agent'})
            check(event_update['ok'] and evt.location == 'Lieu Agent', 'outil update_event modifie événement ciblé')
            task_new, _ = A._agent_exec('save_event_task', {'event_id': evt.id, 'title': 'Tâche agent test', 'priority': 'high'})
            check(task_new['ok'] and A.db.session.get(A.EventTask, task_new['task_id']).priority == 'high',
                  'outil save_event_task crée tâche validée')
            task_status, _ = A._agent_exec('toggle_event_task', {'event_id': evt.id, 'task_id': task_new['task_id'], 'done': True})
            check(task_status['ok'] and A.db.session.get(A.EventTask, task_new['task_id']).status == 'done',
                  'outil toggle_event_task termine la tâche')
            task_list, _ = A._agent_exec('get_event_tasks', {'event_id': evt.id})
            check(task_list['ok'] and any(t['id'] == task_new['task_id'] for t in task_list['tasks']),
                  'outil get_event_tasks lit la checklist')
            if staff_user:
                assign, _ = A._agent_exec('assign_event_staff', {'event_id': evt.id, 'user_id': staff_user.id, 'role': 'Technicien'})
                check(assign['ok'], 'outil assign_event_staff assigne le membre ciblé')
        order_new, _ = A._agent_exec('save_material_order', {'title': 'Commande Agent Test', 'priority': 'haute'})
        check(order_new['ok'] and A.db.session.get(A.MaterialOrder, order_new['order_id']).priority == 'haute',
              'outil save_material_order crée commande')
        orders_list, _ = A._agent_exec('list_material_orders', {})
        check(orders_list['ok'] and any(x['id'] == order_new['order_id'] for x in orders_list['items']),
              'outil list_material_orders liste la commande')
        kit_new, _ = A._agent_exec('save_kit', {'name': 'Kit Agent Test'})
        check(kit_new['ok'], 'outil save_kit crée kit')
        item_new, _ = A._agent_exec('save_kit_item', {'kit_id': kit_new['kit_id'], 'equipment_id': eq_new.id, 'quantity': 2})
        check(item_new['ok'] and A.KitItem.query.filter_by(kit_id=kit_new['kit_id'], equipment_id=eq_new.id).first().quantity == 2,
              'outil save_kit_item met à jour la composition')
        kit_list, _ = A._agent_exec('list_kits', {})
        check(kit_list['ok'] and any(k['id'] == kit_new['kit_id'] for k in kit_list['items']),
              'outil list_kits retourne sa composition')

# Vérifie que les nouveaux outils d'écriture passent eux aussi par la confirmation serveur.
A._agent_rate.clear()
A._ai_chat_messages = lambda m, temperature=0.2: json.dumps({'tool': 'create_equipment', 'params': {'name': 'Equipment Confirm Gate'}})
r = client.post('/api/ai/agent', json={'message': 'ajoute une fiche matériel'})
d = r.get_json()
check(r.status_code == 200 and d.get('pending_action', {}).get('tool') == 'create_equipment',
      'nouveau write-tool suspendu à confirmation')
with A.app.app_context():
    check(A.Equipment.query.filter_by(name='Equipment Confirm Gate').first() is None,
          'nouveau write-tool ne modifie pas la base avant confirmation')
confirmed = client.post('/api/ai/agent/confirm', json={'token': d['pending_action']['token']})
with A.app.app_context():
    check(confirmed.status_code == 200 and A.Equipment.query.filter_by(name='Equipment Confirm Gate').first() is not None,
          'nouveau write-tool exécuté après confirmation')

print(f'\n🎉 TOUS LES TESTS PASSENT ({ok} vérifications)')
