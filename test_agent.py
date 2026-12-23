"""Tests de l'assistant IA intégré (boucle d'outils simulée — pas d'appel réseau)."""
import os, json, sys, tempfile
os.environ['FLASK_DEBUG'] = '1'
# Base jetable : tests rejouables, et jamais exécutés contre la vraie base.
_tmp_db = tempfile.TemporaryDirectory()
os.environ['DATABASE_URL'] = 'sqlite:///' + os.path.join(_tmp_db.name, 'test.db')
os.environ.pop('OPENAI_API_KEY', None)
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
ret = (A.today_tn() + timedelta(days=5)).isoformat()  # jamais une date fixe : elle finirait dans le passé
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
from datetime import datetime, timedelta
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
r = client.post('/api/ai/agent', json={'message':'deamin quels sont les évènements ?'})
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

# ── 22. Erreurs IA : mapping HTTP complet, à travers la vraie route et un urlopen simulé ──
import io, logging, socket, time
FAKE_KEY = os.environ['GROQ_API_KEY']
A._ai_chat_messages = _REAL_AI_CHAT_MESSAGES
log_stream = io.StringIO()
log_handler = logging.StreamHandler(log_stream)
A.app.logger.addHandler(log_handler)

class _Resp:
    status = 200
    def __init__(self, content, finish='stop'):
        self.body = json.dumps({'choices': [{'message': {'content': content}, 'finish_reason': finish}],
                                'usage': {'prompt_tokens': 11, 'completion_tokens': 7}}).encode()
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self): return self.body

def http_error(code, body='{}', headers=None):
    return urllib.error.HTTPError('https://api.groq.com', code, 'err', headers or {}, io.BytesIO(body.encode()))

def provider(*outcomes):
    """urlopen simulé : joue chaque résultat dans l'ordre, puis répète le dernier."""
    sent = []
    def _open(req, timeout):
        sent.append({'payload': json.loads(req.data), 'timeout': timeout})
        out = outcomes[min(len(sent), len(outcomes)) - 1]
        if callable(out): out = out()
        if isinstance(out, BaseException): raise out
        return out
    return _open, sent

def ask(message, *outcomes):
    A._agent_rate.clear(); A._agent_ai_calls.clear()
    _open, sent = provider(*outcomes)
    with patch('urllib.request.urlopen', _open):
        return client.post('/api/ai/agent', json={'message': message}), sent

leak = json.dumps({'error': {'message': f'Incorrect API key provided: {FAKE_KEY} or gsk_abc***wxyz'}})
for code, want, needle in ((401, 502, 'Clé API IA invalide'), (403, 502, 'Clé API IA invalide'),
                           (404, 502, 'GROQ_MODEL'), (413, 502, 'trop volumineuse'),
                           (400, 502, 'refusée par le fournisseur'), (500, 502, 'temporairement indisponible'),
                           (503, 502, 'temporairement indisponible')):
    r, sent = ask('bonjour', lambda code=code: http_error(code, leak))
    d = r.get_json()
    check(r.status_code == want and needle in d['error'] and d['ok'] is False and d['code'] == f'ai_http_{code}',
          f'erreur fournisseur {code} -> {want} + message clair')
    check(len(sent) == 1, f'erreur {code}: aucun retry')
    check(FAKE_KEY not in r.get_data(as_text=True) and 'gsk_abc' not in r.get_data(as_text=True),
          f'erreur {code}: aucune clé dans la réponse')
check(FAKE_KEY not in log_stream.getvalue() and 'gsk_abc' not in log_stream.getvalue(), 'aucune clé dans les logs')

r, sent = ask('bonjour', lambda: http_error(429, headers={'Retry-After': '42'}))
check(r.status_code == 429 and '42 s' in r.get_json()['error'] and r.headers.get('Retry-After') == '42' and len(sent) == 1,
      '429 Retry-After long: pas de retry, durée transmise')
r, sent = ask('bonjour', lambda: http_error(429))
check(r.status_code == 429 and r.get_json()['error'] and 'Retry-After' not in r.headers and len(sent) == 1,
      '429 sans Retry-After: pas de retry')
with patch('time.sleep') as slept:
    r, sent = ask('bonjour', lambda: http_error(429, headers={'retry-after': '3'}), lambda: _Resp('{"reply":"ok"}'))
    check(r.status_code == 200 and len(sent) == 2 and slept.call_args[0][0] == 3, '429 court: attend Retry-After puis réussit')
    r, sent = ask('bonjour', lambda: http_error(429, headers={'Retry-After': '3'}))
    check(r.status_code == 429 and len(sent) == 2, '429 répété: un seul retry')
    slept.reset_mock()
    with patch.dict(os.environ, {'AGENT_DEADLINE_SECONDS': '3'}):
        r, sent = ask('bonjour', lambda: http_error(429, headers={'Retry-After': '3'}))
    check(r.status_code == 429 and len(sent) == 1 and not slept.called, '429: pas de retry si la deadline ne le permet pas')

for exc in (socket.timeout('timed out'), urllib.error.URLError(socket.timeout('timed out'))):
    r, _ = ask('bonjour', exc)
    check(r.status_code == 504 and r.get_json()['code'] == 'ai_timeout' and r.get_json()['error'], 'timeout fournisseur -> 504')
for exc in (urllib.error.URLError('Name or service not known'), ConnectionResetError('reset')):
    r, _ = ask('bonjour', exc)
    check(r.status_code == 502 and r.get_json()['code'] == 'ai_unreachable' and 'joindre' in r.get_json()['error'],
          'panne réseau -> 502 + message dédié')
r, _ = ask('bonjour', KeyError('choices'))
check(r.status_code == 500 and r.get_json()['code'] == 'internal_error', 'exception inconnue -> 500')
with patch.dict(os.environ, {'GROQ_API_KEY': ''}):
    r, _ = ask('bonjour', _Resp('{}'))
check(r.status_code == 503 and r.get_json()['code'] == 'not_configured' and r.get_json()['error'], 'not_configured -> 503')
with A.app.test_request_context('/'):
    resp, status = A._agent_error_response(RuntimeError('agent_ai_rate_limited'))
check(status == 429 and resp.get_json()['error'], 'limite interne -> 429')
with patch.dict(os.environ, {'GROQ_API_KEY': 'gsk_abc\ndef'}):
    log_stream.truncate(0); log_stream.seek(0)
    r, sent = ask('bonjour', _Resp('{}'))
check(r.status_code == 502 and not sent and 'gsk_abc' not in log_stream.getvalue(), 'clé mal formée: refusée sans fuite dans les logs')

# ── 23. Payload, deadline, réponse tronquée, journalisation ──
log_stream.truncate(0); log_stream.seek(0)
r, sent = ask('bonjour', _Resp('{"reply":"ok"}'))
check(sent[0]['payload'].get('max_tokens') == 1500, 'max_tokens=1500 dans le payload')
check(sent[0]['payload'].get('reasoning_effort') == 'low', 'reasoning_effort conservé')
check('appel n°1 status=200' in log_stream.getvalue() and 'prompt_tokens=11 completion_tokens=7' in log_stream.getvalue(),
      'appel IA journalisé avec tokens')
with patch.dict(os.environ, {'AGENT_MAX_TOKENS': '900', 'AGENT_DEADLINE_SECONDS': '5'}):
    r, sent = ask('bonjour', _Resp('{"reply":"ok"}'))
check(sent[0]['payload']['max_tokens'] == 900, 'AGENT_MAX_TOKENS respecté')
check(0 < sent[0]['timeout'] <= 5, 'timeout HTTP borné par la deadline')
check(A._agent_deadline.value is None, 'deadline remise à None après une réussite')
ask('bonjour', http_error(500))
check(A._agent_deadline.value is None, 'deadline remise à None après une erreur')
with A.app.test_request_context('/api/ai/agent'):
    A._agent_deadline.value = time.monotonic() - 1
    try:
        A._ai_chat_messages([{'role': 'user', 'content': 'x'}]); expired = False
    except TimeoutError:
        expired = True
    finally:
        A._agent_deadline.value = None
check(expired, 'deadline dépassée -> TimeoutError sans appel réseau')
for content in ('', '{"reply":"début de rép'):
    r, sent = ask('quel est le stock de chaises', _Resp(content, 'length'))
    check(r.status_code == 200 and 'tronquée' in r.get_json()['reply'] and len(sent) == 1,
          'finish_reason=length: message explicite, ni vide ni JSON coupé')

# ── 24. Budget de contexte ──
def est(ms): return sum((len(m.get('content') or '') + len(json.dumps(m.get('tool_calls') or ''))) // 4 for m in ms)
def native(i, size=3000):
    return [{'role': 'assistant', 'content': None, 'tool_calls': [{'id': f'c{i}', 'type': 'function',
             'function': {'name': 'get_schedule', 'arguments': '{}'}}]},
            {'role': 'tool', 'tool_call_id': f'c{i}', 'content': 'r' * size}]
def by_protocol(i, size=3000):
    return [{'role': 'assistant', 'content': json.dumps({'tool': 'get_event', 'params': {'event_id': i}})},
            {'role': 'user', 'content': f"RÉSULTAT DE L'OUTIL get_event :\n<donnees_outil>{'r' * size}</donnees_outil>\n\nPoursuis"}]
for label, pair in (('tool_calls natifs', native), ('protocole JSON', by_protocol)):
    big = [{'role': 'system', 'content': 'S' * 1000}, {'role': 'user', 'content': 'vieux'}] + pair(0) \
        + [{'role': 'assistant', 'content': 'vieille réponse'}, {'role': 'user', 'content': 'MA QUESTION'}]
    for i in range(1, 7): big += pair(i)
    snapshot = json.dumps(big)
    for budget in (4000, 1000):
        out = A._agent_trim_to_budget(big, budget)
        check(out[0] == big[0] and any(m['content'] == 'MA QUESTION' for m in out), f'{label}/{budget}: système + dernière question conservés')
        check(est(out) <= budget, f'{label}/{budget}: budget respecté ({est(out)})')
        check(not any(m['content'] == 'vieux' for m in out), f'{label}/{budget}: ancien échange retiré en premier')
        rest = out[2:]
        check(rest and len(rest) % 2 == 0 and all(
            a['role'] == 'assistant' and (b.get('tool_call_id') == a['tool_calls'][0]['id'] if pair is native
                                          else b['content'].startswith('RÉSULTAT') and '</donnees_outil>' in b['content'])
            for a, b in zip(rest[::2], rest[1::2])), f'{label}/{budget}: paires appel/résultat intactes')
    check(json.dumps(big) == snapshot, f'{label}: messages d’origine non modifiés')
small = [{'role': 'system', 'content': 's'}, {'role': 'user', 'content': 'q'}]
check(A._agent_trim_to_budget(small, 4000) == small, 'sous le budget: rien ne change')
compact = A._agent_compact_result({'ok': True, 'count': 80, 'items': [{'id': i, 'name': f'Article {i}'} for i in range(80)]})
check(len(compact) <= 1500 and len(json.loads(compact)['items']) > 5 and json.loads(compact)['truncated'],
      'longue liste raccourcie au lieu d’être entièrement perdue')
with A.app.test_request_context('/assistant'):
    login_user(A.User.query.filter_by(email='admin@imagine-events.com').first())
    full_prompt = A._agent_system_prompt(A._agent_tool_catalog())
check(len(full_prompt) < 5000, f'prompt complet avec 32 outils < 5000 caractères ({len(full_prompt)})')

# ── 25. Garde-fous ──
with A.app.app_context():
    A.db.session.add(A.Equipment(name='Chaises pliantes', category_id=A.Category.query.first().id,
                                 total_quantity=20, available_quantity=20))
    A.db.session.commit()
check(not A._agent_reply_claims_action_success('Le stock enregistré est de 20 chaises.', [], 'quel est le stock de chaises'),
      'question de stock: pas de correction de faux succès')
check(A._agent_reply_claims_action_success("C'est fait.", [], 'ajoute 3 chaises'), 'action demandée: faux succès détecté')
check(not A._agent_has_word('quelle liste cette semaine, tu passes combien', A._DATA_Q_KEYWORDS), 'mots courants: aucun déclenchement')
check(not A._agent_has_word('un stockage', ('stock',)) and A._agent_has_word('le STOCK ?', ('stock',)), 'mots entiers uniquement')
r, sent = ask('quel est le stock de chaises', _Resp('{"tool":"search_equipment","params":{"query":"chaise"}}'),
              _Resp('{"reply":"Le stock enregistré est de 20 chaises."}'))
check(r.status_code == 200 and len(sent) == 2, 'question de stock: réponse acceptée sans correction')
r, sent = ask('ajoute un événement et liste le stock', _Resp(json.dumps({'reply': "C'est fait, événement créé."})))
corrections = sum('RÈGLE NON RESPECTÉE' in m['content'] for m in sent[-1]['payload']['messages'])
check(len(sent) == 2 and corrections == 1, f'une seule correction par requête ({len(sent)} appels)')

r, sent = ask('crée un événement demain', _Resp(json.dumps({'reply': "À quelle heure commence l'événement ?"})))
check(len(sent) == 1 and 'quelle heure' in r.get_json()['reply'], 'demande de précision: acceptée sans correction')
check(A._agent_reply_is_unverified('Il reste 20 chaises en stock, je les ajoute ?', [], 'ajoute du stock'),
      'question contenant un chiffre non vérifié: toujours corrigée')
check(A._agent_reply_is_unverified('Aucun événement demain. Autre chose ?', [], 'quels événements demain ?'),
      'fausse absence suivie d’une question: toujours corrigée')

# ── 25bis. Cas réels signalés : chiffres inventés, id oublié, staff ──
fake_stock = "Voici le stock actuel des chaises :\n- 120 unités disponibles\n- 5 en réparation\n- 2 réservées"
for question in ('quel est le stock de chaises', 'combien de chaises', 'et les chaises ?'):
    r, sent = ask(question, lambda: _Resp(json.dumps({'reply': fake_stock})))
    check('120' not in r.get_json()['reply'] and len(sent) == 2, f'« {question} »: chiffres inventés jamais affichés')
r, sent = ask('combien de chaises', lambda: _Resp('{"reply":"Il y a 120 chaises."}'),
              lambda: _Resp('{"tool":"search_equipment","params":{"query":"chaises"}}'), lambda: _Resp('{"reply":"Il y a 20 chaises."}'))
check(r.get_json()['reply'] == 'Il y a 20 chaises.' and r.get_json()['steps'][0]['evidence_count'] > 0,
      'après correction: base consultée puis vraie réponse affichée')
r, sent = ask('combien de licornes', lambda: _Resp('{"tool":"search_equipment","params":{"query":"licorne"}}'),
              lambda: _Resp('{"reply":"Il y a 12 licornes."}'))
check('12' not in r.get_json()['reply'], 'recherche vide: chiffre inventé bloqué')
r, sent = ask('combien de licornes', lambda: _Resp('{"tool":"search_equipment","params":{"query":"licorne"}}'),
              lambda: _Resp('{"reply":"Aucun article « licorne » trouvé."}'))
check('Aucun' in r.get_json()['reply'] and len(sent) == 2, 'recherche vide: « aucun » accepté')
r, sent = ask('bonjour', lambda: _Resp('{"reply":"Bonjour ! Comment puis-je vous aider ?"}'))
check(len(sent) == 1, 'salutation: aucune correction')
with A.app.app_context():
    cat = A.Category(name='Zébrures scéniques'); A.db.session.add(cat); A.db.session.flush()
    A.db.session.add_all([A.Equipment(name=f'Projecteur LED {i}', category_id=cat.id, total_quantity=2, available_quantity=2)
                          for i in range(30)])
    chebe = A.Event(title='chebe', event_date=A.today_tn() + timedelta(days=1), end_date=A.today_tn() + timedelta(days=4))
    blank = A.User(email='sans-nom@test.tn', full_name=' '); blank.set_password('x')
    A.db.session.add_all([chebe, blank]); A.db.session.flush()
    admin_id = A.User.query.filter_by(email='admin@imagine-events.com').first().id
    A.db.session.add_all([A.EventAssignment(event_id=chebe.id, user_id=u, role='Technicien') for u in (admin_id, blank.id)])
    A.db.session.commit(); chebe_id = chebe.id
    found = A._tool_search_equipment({'query': 'zebrure'})
    check(found['articles_trouves'] == 30 and found['totaux']['unites'] == 60 and len(found['items']) == 8,
          'recherche: catégorie, accents, pluriel et totaux exacts')
    check(A._tool_search_equipment({'query': 'chaise pliante'})['count'] >= 1, 'recherche: singulier trouve le pluriel')
    staff = A._tool_get_event({'event_id': chebe_id})['event']
    check(staff['staff_total'] == 2 and all(p['nom'].strip() for p in staff['staff']), 'staff: aucun nom vide (email en secours)')
ask('quels événements demain ?', lambda: _Resp('{"tool":"get_schedule","params":{}}'), lambda: _Resp('{"reply":"« chebe » est prévu demain."}'))
r, sent = ask('quels sont ses staff', lambda: _Resp('{"reply":"Peux-tu me préciser l\'ID de l\'événement ?"}'),
              lambda: _Resp(json.dumps({'tool': 'get_event', 'params': {'event_id': chebe_id}})),
              lambda: _Resp(json.dumps({'reply': '- Admin Imagine\n- sans-nom@test.tn\n-'})))
last_user = [m['content'] for m in sent[0]['payload']['messages'] if m['role'] == 'user'][-1]
check(f'événement {chebe_id} = chebe' in last_user, 'suivi: id de « chebe » rappelé à la question suivante')
check(len(sent) == 3 and r.get_json()['reply'].endswith('sans-nom@test.tn'), 'suivi: demande d’ID refusée, staff lu, puce vide retirée')
check(A._agent_asks_for_id("Firas, pour obtenir le staff, indique-moi l'ID exact de l'événement.")
      and not A._agent_asks_for_id("L'événement 42 a pour staff : Firas."), 'demande d’ID reconnue')

# ── 25ter. « Recherche en cours… » : le serveur consulte la base à la place du modèle ──
wait = '{"reply":"Recherche du stock de chaises en cours..."}'
r, sent = ask('quel est le stock de chaises', lambda: _Resp(wait))
d = r.get_json()
check('en cours' not in d['reply'] and '20 disponible(s)' in d['reply'] and 'Chaises pliantes' in d['reply'],
      'annonce répétée: vrai stock affiché par le serveur')
check(len(sent) == 2 and d['steps'][0]['tool'] == 'search_equipment', 'annonce: base consultée, 2 appels IA au plus')
r, sent = ask('quel est le stock de chaises', lambda: _Resp(wait), lambda: _Resp('{"reply":"Il y a 20 chaises disponibles."}'))
check(r.get_json()['reply'] == 'Il y a 20 chaises disponibles.' and 'Chaises pliantes' in sent[1]['payload']['messages'][-1]['content'],
      'annonce unique: le modèle répond avec les données lues par le serveur')
r, sent = ask('combien de chaises', lambda: _Resp(json.dumps({'reply': fake_stock})))
check('120' not in r.get_json()['reply'] and '20 disponible(s)' in r.get_json()['reply'], 'chiffres inventés deux fois: vrai stock affiché')
r, sent = ask('quels événements demain ?', lambda: _Resp('{"reply":"Je vais consulter le planning."}'))
check('chebe' in r.get_json()['reply'] and r.get_json()['steps'][0]['tool'] == 'get_schedule', 'annonce planning: vrais événements affichés')
r, sent = ask('quels sont ses staff', lambda: _Resp('{"reply":"Un instant, je vérifie…"}'))
check('Admin Imagine' in r.get_json()['reply'], 'annonce staff: vrai staff du dernier événement affiché')
r, sent = ask('quels emprunts en cours', lambda: _Resp('{"reply":"Recherche en cours…"}'))
check(r.get_json()['steps'][0]['tool'] == 'list_borrows' and 'mprunt' in r.get_json()['reply'], 'annonce emprunts: vraie liste affichée')
with A.app.app_context():
    before = A.Event.query.count()
r, sent = ask('crée un événement gala demain', lambda: _Resp('{"reply":"Je vais créer l\'événement."}'))
with A.app.app_context():
    check(A.Event.query.count() == before and "rien n'a été modifié" in r.get_json()['reply'], 'annonce d’action: rien créé, dit clairement')
for text in ('Voici les emprunts en cours :\n- 2 chaises', 'Bonjour !', 'Quel article cherchez-vous ?', 'Il y a 20 chaises.'):
    check(not A._agent_is_announcement(text), f'pas une annonce: « {text[:30]} »')

# ── 25quater. Cas réels : appel natif rejeté par Groq, réponse vide, « staffs » ──
def rejected(generation=None):
    err = {'message': 'Tool choice is none, but model called a tool', 'type': 'invalid_request_error', 'code': 'tool_use_failed'}
    if generation is not None: err['failed_generation'] = generation
    return lambda: http_error(400, json.dumps({'error': err}))
native_call = json.dumps({'name': 'functions.get_event', 'arguments': {'event_id': chebe_id}})
r, sent = ask('qules ont ses staff', rejected(native_call), lambda: _Resp('{"reply":"Staff : Admin Imagine."}'))
d = r.get_json()
check(r.status_code == 200 and d['steps'][0]['tool'] == 'get_event' and d['reply'] == 'Staff : Admin Imagine.' and len(sent) == 2,
      'appel natif rejeté: récupéré et exécuté, sans appel IA en plus')
r, sent = ask('qules ont ses staff', rejected())
check(r.status_code == 200 and 'Admin Imagine' in r.get_json()['reply'], 'appel natif irrécupérable: le serveur affiche le vrai staff')
for question in ('qules sont les staffs', 'qui est le staff de chebe'):
    r, sent = ask(question, lambda: _Resp(''))
    check('Admin Imagine' in r.get_json()['reply'], f'réponse vide à « {question} »: vrai staff affiché')
r, sent = ask('bonjour', lambda: _Resp(''), lambda: _Resp('{"reply":"Bonjour !"}'))
check(r.get_json()['reply'] == 'Bonjour !', 'réponse vide: une relance suffit')
r, sent = ask('bonjour', lambda: _Resp('{"foo": 1}'))
check('foo' not in r.get_json()['reply'] and r.get_json()['reply'], 'JSON inconnu: jamais affiché brut')
with A.app.app_context(): before = A.Event.query.count()
r, sent = ask('crée un événement gala demain', rejected(json.dumps({'name': 'create_event', 'arguments': json.dumps({'title': 'Gala', 'event_date': '2027-01-05'})})))
with A.app.app_context():
    check(r.get_json().get('pending_action', {}).get('tool') == 'create_event' and A.Event.query.count() == before,
          'écriture en appel natif: confirmation toujours exigée')
r, sent = ask('bonjour', rejected(json.dumps({'name': 'drop_database', 'arguments': {}})), lambda: _Resp('{"reply":"ok"}'))
check(r.get_json()['steps'] == [] and 'inconnu ou non autorisé' in sent[1]['payload']['messages'][-1]['content'], 'appel natif inconnu: refusé')

# ── 25quinquies. Vocabulaire métier et emprunts groupés ──
with A.app.app_context():
    divers = A.Category(name='Divers'); A.db.session.add(divers); A.db.session.flush()
    A.db.session.add_all([A.Equipment(name=n, category_id=divers.id, total_quantity=q, available_quantity=q, description=d)
                          for n, q, d in (('Enceinte RCF', 6, ''), ('Console de mixage Yamaha', 1, ''), ('Pouf Zeta', 4, 'housse microfibre'))])
    A.db.session.commit()
    def names(q): return [i['name'] for i in A._tool_search_equipment({'query': q, 'limit': 100})['items']]
    for q in ('sono', 'matériel de sono', 'mon matériel de sonorisation', 'son', 'audio'):
        n = names(q)
        check({'Enceinte RCF', 'Console de mixage Yamaha'} <= set(n) and 'Pouf Zeta' not in n and 'Chaises pliantes' not in n,
              f'recherche « {q} »: tout le matériel de sono, rien d’autre')
    typo = A._tool_search_equipment({'query': 'encinte rfc'})
    check('Enceinte RCF' in [i['name'] for i in typo['items']] and 'avertissement' in typo, 'faute de frappe: proposition signalée comme approximative')
    none = A._tool_search_equipment({'query': 'licorne'})
    check(none['count'] == 0 and none['categories_existantes'], 'rien trouvé: catégories existantes proposées')
    rcf, yam = (A.Equipment.query.filter_by(name=n).first().id for n in ('Enceinte RCF', 'Console de mixage Yamaha'))
    back = (A.today_tn() + timedelta(days=2)).isoformat()
    before = A.Borrow.query.count()
r, sent = ask('mon matériel de sono ?', lambda: _Resp('{"reply":"Recherche en cours…"}'))
check('Enceinte RCF' in r.get_json()['reply'], 'sono: le serveur affiche les vrais articles')
def borrow(eid, qty): return {'tool': 'create_borrow', 'params': {'equipment_id': eid, 'quantity': qty, 'return_date': back}}
for label, text in (('liste tools', json.dumps({'tools': [borrow(rcf, 2), borrow(yam, 1)]})),
                    ('objets à la suite', json.dumps(borrow(rcf, 2)) + '\n' + json.dumps(borrow(yam, 1)))):
    r, sent = ask('emprunte 2 enceintes RCF et la console Yamaha', lambda: _Resp(text))
    act = r.get_json()['pending_action']
    check('2 × Enceinte RCF' in act['details'] and '1 × Console de mixage Yamaha' in act['details'], f'{label}: les 2 références dans une seule confirmation')
with A.app.app_context(): check(A.Borrow.query.count() == before, 'emprunt groupé: rien avant confirmation')
check('Enceinte RCF' in client.get('/assistant').get_data(as_text=True), 'emprunt groupé: toujours visible après rechargement')
c = client.post('/api/ai/agent/confirm', json={'token': act['token']}).get_json()
with A.app.app_context(): check(A.Borrow.query.count() == before + 2 and [s['ok'] for s in c['steps']] == [True, True], 'emprunt groupé: 2 emprunts créés')
check(client.post('/api/ai/agent/confirm', json={'token': act['token']}).status_code == 400, 'emprunt groupé: jeton à usage unique')
r, sent = ask('emprunte 1 enceinte et 1 console', lambda: _Resp(json.dumps({'tools': [borrow(rcf, 1), borrow(yam, 1)]})))
c = client.post('/api/ai/agent/confirm', json={'token': r.get_json()['pending_action']['token']}).get_json()
check('1 action(s) réussie(s) sur 2' in c['reply'] and 'ÉCHEC' in c['reply'] and 'Stock insuffisant' in c['reply'], 'emprunt groupé: échec partiel dit clairement')
r, sent = ask('emprunte une enceinte et une console', lambda: _Resp(json.dumps({'tools': [
    {'tool': 'search_equipment', 'params': {'query': 'enceinte'}}, {'tool': 'search_equipment', 'params': {'query': 'console'}}]})),
    lambda: _Resp('{"reply":"Quelle date de retour ?"}'))
check(len(r.get_json()['steps']) == 2 and len(sent) == 2, 'deux recherches en un seul appel IA')
r, sent = ask('emprunte et pirate', lambda: _Resp(json.dumps({'tools': [borrow(rcf, 1), {'tool': 'drop_all', 'params': {}}]})), lambda: _Resp('{"reply":"Impossible."}'))
check('pending_action' not in r.get_json(), 'groupe contenant un outil inconnu: refusé en entier')

# ── 25sexies. Fautes de frappe, dates, enchaînement d'étapes ──
import random
with A.app.app_context():
    for typed, wanted in (('qules sont les staf de l evenemetns', 'staff evenement'), ('deamin quels evenment', 'demain evenement'),
                          ('evennement apre demin', 'evenement demain'), ('stok de chese', 'stock chaise'), ('matos de sonno', 'materiel sono'),
                          ('empreinte 2 anseinte pr vendrdi', 'emprunte enceinte vendredi'), ('anprunte 2 micrro', 'emprunte micro'),
                          ('supprme le clien', 'supprime client'), ('plannig samdi', 'planning samedi'), ('ghodwa event', 'demain evenement'),
                          ('le staff de cheeb', 'staff chebe')):
        fixed = A._agent_read_message(typed)[0]
        check(set(wanted.split()) <= set(fixed.split()), f'fautes: « {typed} » -> « {fixed} »')
    for good in ('je demande une table pour la salle', 'comment ca marche', 'quel est le numero du client', 'cable et table',
                 'reunion dimanche matin a l hotel', 'il faut livrer avant midi', 'on change la date de fin', 'le montant du devis',
                 'peux tu expliquer comment faire une sauvegarde', 'la camionnette part a huit heure', 'il manque du monde ce soir',
                 'bonjour tu va bien', 'qui a la cle du depot', 'le chauffeur est malade', 'donne moi un conseil pour la pluie'):
        check(A._agent_read_message(good)[0] == A._agent_norm(good), f'phrase correcte inchangée: « {good} »')
    sample = [w for w in sorted(A._FRENCH_WORDS)[::10] if w not in A._AGENT_ALIASES]
    altered = [w for w in sample if A._agent_read_message(w)[0] != A._agent_norm(w)]
    check(len(sample) > 1500 and not altered, f'{len(sample)} mots français réels: aucun déformé ({altered[:5]})')
    # Mesure : une faute aléatoire par mot (oubli, doublon, inversion, touche voisine).
    rng = random.Random(7); near = dict(zip('azertyuiopqsdfghjklmwxcvbn', 'zertyuiopmsdfghjklmpxcvbn,'))
    total = right = 0
    for word in sorted(w for w in A._AGENT_CORE_WORDS if len(w) >= 6 and w.isalpha()):
        for _ in range(20):
            i = rng.randrange(1, len(word) - 1)
            bad = rng.choice((word[:i] + word[i+1:], word[:i] + word[i] + word[i:], word[:i] + word[i+1] + word[i] + word[i+2:],
                              word[:i] + near.get(word[i], 'e').replace(',', 'b') + word[i+1:]))
            got = A._close_word(bad, A._AGENT_CORE_WORDS) or bad
            total += 1; right += got == word or got[:5] == word[:5]
    check(right / total > 0.93, f'fautes générées: {right}/{total} comprises ({100 * right // total} %)')
    A.db.session.add(A.Client(name='Banque Zitouna')); A.db.session.commit()
    check(A._tool_search_clients({'query': 'banqe zitona'})['items'][0]['name'] == 'Banque Zitouna', 'client retrouvé malgré les fautes')
    check(A._tool_search_staff({'query': 'admn imagin'})['count'] >= 1, 'membre retrouvé malgré les fautes')
    today = A.today_tn()
    hint = ' '.join(A._agent_dates_hint('jusqu a vendredi'))
    friday = today + timedelta(days=(4 - today.weekday()) % 7 or 7)
    check(friday.isoformat() in hint and friday.weekday() == 4, 'date exacte de « vendredi » fournie au modèle')
    check(A._agent_schedule_params('evenemen dmain ' + A._agent_read_message('evenemen dmain')[0], {})['date_from'] == (today + timedelta(days=1)).isoformat(),
          '« dmain » interrogé à la bonne date')
r, sent = ask('qi est le staf de cheeb', lambda: _Resp('{"tool":"get_event","params":{}}'), lambda: _Resp('{"reply":"Admin Imagine."}'))
check(r.get_json()['steps'][0]['ok'] and f'événement {chebe_id} = chebe' in sent[0]['payload']['messages'][-1]['content'],
      'événement mal orthographié: retrouvé sans demander l’ID')
r, sent = ask('crée le gala Omega demain et emprunte 2 enceintes pour lui', lambda: _Resp(json.dumps({
    'tool': 'create_event', 'params': {'title': 'Gala Omega', 'event_date': back}, 'suite': 'emprunter 2 enceintes RCF pour Gala Omega'})))
act = r.get_json()['pending_action']
check(act['suite'].startswith('emprunter'), 'enchaînement: étape suivante annoncée avant confirmation')
c = client.post('/api/ai/agent/confirm', json={'token': act['token']}).get_json()
with A.app.app_context(): omega = A.Event.query.filter_by(title='Gala Omega').first().id
check(c['next'] == 'emprunter 2 enceintes RCF pour Gala Omega', 'enchaînement: étape suivante transmise après réussite')
follow = borrow(rcf, 2); follow['params']['event_id'] = omega
r, sent = ask('Suite : ' + c['next'], lambda: _Resp(json.dumps(follow)))
check(f'événement {omega} = Gala Omega' in sent[0]['payload']['messages'][-1]['content'], 'enchaînement: id du nouvel événement connu')
check('Gala Omega' in r.get_json()['pending_action']['details'], 'enchaînement: 2e étape soumise à sa propre confirmation')
r, sent = ask('emprunte 99 consoles puis préviens', lambda: _Resp(json.dumps({**borrow(yam, 99), 'suite': 'autre chose'})))
c = client.post('/api/ai/agent/confirm', json={'token': r.get_json()['pending_action']['token']}).get_json()
check(c['steps'][0]['ok'] is False and c['next'] == '', 'enchaînement: arrêté si une étape échoue')

# ── 25septies. Suppression manuelle d'un événement lié à un emprunt et à un rappel ──
from sqlalchemy import event as sa_event
def _strict_fk(dbapi_conn, *_):
    dbapi_conn.execute('PRAGMA foreign_keys=ON')  # SQLite se comporte alors comme PostgreSQL
with A.app.app_context():
    strict_engine = A.db.engine
    evt = A.Event(title='À supprimer', event_date=A.today_tn(), end_date=A.today_tn()); A.db.session.add(evt); A.db.session.flush()
    doomed = evt.id; uid = A.User.query.first().id
    loan = A.Borrow(user_id=uid, equipment_id=rcf, quantity=1, expected_return_date=A.today_tn(), event_id=doomed, event_name=evt.title)
    A.db.session.add_all([loan, A.EventReminder(event_id=doomed, type='j-1'), A.EventAssignment(event_id=doomed, user_id=uid),
                          A.EventTask(event_id=doomed, title='Tâche')])
    A.db.session.commit(); loan_id = loan.id
    A.db.session.remove(); strict_engine.dispose(); sa_event.listen(strict_engine, 'connect', _strict_fk)
r = client.post(f'/schedule/{doomed}/delete')
with A.app.app_context():
    loan = A.db.session.get(A.Borrow, loan_id)
    check(r.status_code == 302 and A.db.session.get(A.Event, doomed) is None, 'événement avec emprunt et rappel: supprimé')
    check(loan.event_id is None and loan.status == 'active' and loan.event_name == 'À supprimer', 'suppression: emprunt en cours conservé')
    check(A.EventReminder.query.filter_by(event_id=doomed).count() == 0, 'suppression: rappels retirés')
    A.db.session.remove(); sa_event.remove(strict_engine, 'connect', _strict_fk); strict_engine.dispose()
check(client.post(f'/schedule/{doomed}/delete').status_code == 302, 'événement déjà supprimé: pas d’erreur')

# ── 25octies. Anticipation : alertes, conseils, solutions de rechange ──
with A.app.app_context():
    today = A.today_tn(); D = lambda n: today + timedelta(days=n)
    cat = A.Category(name='Rayon anticipation'); A.db.session.add(cat); A.db.session.flush()
    def item(name, total, **kw):
        e = A.Equipment(name=name, reference=name, total_quantity=total, available_quantity=total, category_id=cat.id, **kw)
        A.db.session.add(e); A.db.session.flush(); return e
    def loan(e, q, a, b, **kw):
        A.db.session.add(A.Borrow(user_id=uid, equipment_id=e.id, quantity=q, pickup_date=D(a), expected_return_date=D(b), **{'status': 'active', **kw}))
    clash, blocked, fine, late_ok = item('Vega Surréservé', 4), item('Vega Bloqué', 2), item('Vega Tranquille', 5), item('Vega Retard', 9)
    full, spare, busy_item = item('Vega Plein', 2), item('Vega Libre', 6), item('Vega Saturé', 1)
    loan(clash, 3, 2, 4); loan(clash, 3, 3, 5)
    loan(blocked, 1, -5, -2); loan(blocked, 2, 6, 7)
    loan(fine, 2, 1, 3); loan(fine, 3, 5, 6)
    loan(late_ok, 1, -9, -4); loan(full, 2, 0, 3)
    loan(busy_item, 1, -40, -30, status='returned', actual_return_date=datetime.combine(D(-30), datetime.min.time()))
    def happening(title, a, b, **kw):
        e = A.Event(title=title, event_date=D(a), end_date=D(b), **{'start_time': '10:00', 'end_time': '12:00', 'location': 'Tunis', **kw}); A.db.session.add(e); A.db.session.flush(); return e
    empty = happening('Soirée Vide', 2, 2); far = happening('Soirée Lointaine', 40, 40); off = happening('Soirée Annulée', 2, 2, status='cancelled')
    one, two, three = happening('Double Un', 9, 9), happening('Double Deux', 9, 9, start_time='11:00', end_time='15:00'), happening('Double Après', 9, 9, start_time='15:00', end_time='18:00')
    who = A.User(email='double@x.tn', full_name='Dora Double', password_hash='x'); A.db.session.add(who); A.db.session.flush()
    A.db.session.add_all([A.EventAssignment(event_id=e.id, user_id=who.id) for e in (one, two, three)]); A.db.session.commit()
    watch = A._depot_watch(); texts = [a['texte'] for a in watch]
    def alert(word): return [a for a in watch if word in a['texte']]
    check(alert('Vega Surréservé')[0]['niveau'] == 'urgent' and '6 unité(s)' in alert('Vega Surréservé')[0]['texte'] and D(3).strftime('%d/%m') in alert('Vega Surréservé')[0]['texte'], 'alerte: surréservation au bon jour')
    check(alert('Vega Bloqué')[0]['niveau'] == 'urgent' and D(6).strftime('%d/%m') in alert('Vega Bloqué')[0]['texte'], 'alerte: retard qui bloque une réservation')
    check(alert('Vega Retard')[0]['niveau'] == 'attention' and '4 jour(s)' in alert('Vega Retard')[0]['texte'], 'alerte: simple retard')
    check(not alert('Vega Tranquille'), 'alerte: pas de faux positif sur des réservations compatibles')
    check('aucun staff' in alert('Soirée Vide')[0]['texte'] and not alert('Soirée Lointaine') and not alert('Soirée Annulée'), 'alerte: événement proche mal préparé seulement')
    dora = alert('Dora Double')
    check(len(dora) == 1 and 'Double Un' in dora[0]['texte'] and 'Double Deux' in dora[0]['texte'], 'alerte: staff sur deux événements en même temps')
    check([a['niveau'] for a in watch] == sorted((a['niveau'] for a in watch), reverse=True), 'alertes: urgentes d’abord')
    tips = A._depot_insights()
    check(any('Vega Saturé : 11 jour(s)' in x for x in tips['stock_epuise_souvent']) and not any('Tranquille' in x for x in tips['stock_epuise_souvent']), 'conseil achat: calculé sur l’usage réel')
    res = A._tool_check_availability({'equipment_id': full.id, 'start_date': D(1).isoformat(), 'end_date': D(2).isoformat()})
    check(res['min_available'] == 0 and res['possible_a_partir_du'] == D(4).strftime('%d/%m/%Y') and any(o['name'] == 'Vega Libre' for o in res['alternatives_meme_categorie']), 'stock épuisé: alternatives et prochaine date')
    ids = (full.id, empty.id)
r, sent = ask('emprunte 2 Vega Plein', lambda: _Resp(json.dumps({'tool': 'create_borrow', 'params': {'equipment_id': ids[0], 'quantity': 2, 'return_date': back}})))
c = client.post('/api/ai/agent/confirm', json={'token': r.get_json()['pending_action']['token']}).get_json()
check('Stock insuffisant' in c['reply'] and 'Vega' in c['reply'].split('Libre aux mêmes dates')[1], 'emprunt refusé: solution de rechange proposée')
r, sent = ask('quelles sont les priorités du dépôt ?', lambda: _Resp('{"reply":"Tout va bien, 3 alertes."}'), lambda: _Resp('{"reply":""}'))
d = r.get_json()
check(d['steps'][0]['tool'] == 'get_stats' and 'Vega Surréservé' in d['reply'], 'priorités: alertes affichées même si le modèle échoue')
r = client.get('/api/ai/agent/brief'); d = r.get_json()
check(r.status_code == 200 and d['total'] == len(watch) and len(d['alertes']) == min(8, len(watch)), 'encart: alertes sans appel IA')
check(A.app.test_client().get('/api/ai/agent/brief').status_code in (302, 401), 'encart: connexion obligatoire')

# ── 25nonies. Mode expert (modèles OpenAI récents) et secours Groq ──
def openai_env(model='gpt-6.1-terra', groq=''):
    return patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test', 'OPENAI_MODEL': model, 'GROQ_API_KEY': groq})
with openai_env():
    r, sent = ask('bonjour', lambda: _Resp('{"reply":"Bonjour !"}'))
    pay = sent[0]['payload']
    check(r.status_code == 200 and 'temperature' not in pay and 'max_tokens' not in pay and pay['max_completion_tokens'] == 5500 and pay['reasoning_effort'] == 'medium', 'expert: réglages GPT-6 corrects')
    check('MODE EXPERT' in pay['messages'][0]['content'], 'expert: consignes avancées')
    many = [lambda: _Resp('{"tool":"list_categories","params":{}}')] * 9 + [lambda: _Resp('{"reply":"Voici les catégories."}')]
    r, sent = ask('liste les catégories', *many)
    check(len(sent) == 10 and r.get_json()['reply'] == 'Voici les catégories.', 'expert: plus de 6 étapes possibles')
    r, sent = ask('bonjour', lambda: http_error(400, json.dumps({'error': {'message': "Unsupported value: 'reasoning_effort'"}})), lambda: _Resp('{"reply":"Bonjour !"}'))
    check(r.status_code == 200 and sent[1]['payload']['reasoning_effort'] == 'low', 'expert: niveau de réflexion refusé -> niveau bas')
    r, sent = ask('bonjour', lambda: http_error(500))
    check(r.status_code == 502 and len(sent) == 1, 'sans clé Groq: pas de secours')
with openai_env('gpt-4o-mini'):
    r, sent = ask('bonjour', lambda: _Resp('{"reply":"Bonjour !"}')); pay = sent[0]['payload']
    check('temperature' in pay and 'max_tokens' in pay and 'reasoning_effort' not in pay and 'MODE EXPERT' not in pay['messages'][0]['content'], 'gpt-4o-mini: comportement inchangé')
with openai_env(groq='gsk-test'):
    r, sent = ask('liste les catégories', lambda: http_error(503), lambda: _Resp('{"tool":"list_categories","params":{}}'), lambda: _Resp('{"reply":"Voici."}'))
    check(r.status_code == 200 and [x['payload']['model'] for x in sent] == ['gpt-6.1-terra', 'openai/gpt-oss-120b', 'openai/gpt-oss-120b'], 'panne OpenAI: Groq prend le relais jusqu’à la fin')
    check('max_tokens' in sent[1]['payload'] and sent[1]['payload']['reasoning_effort'] == 'low', 'secours: réglages Groq')
    r, sent = ask('bonjour', lambda: http_error(401))
    check(r.status_code == 502 and len(sent) == 1 and 'Clé API' in r.get_json()['error'], 'clé OpenAI invalide: signalée, pas masquée')
r, sent = ask('bonjour', lambda: _Resp('{"reply":"Bonjour !"}'))
check('MODE EXPERT' not in sent[0]['payload']['messages'][0]['content'] and sent[0]['payload']['max_tokens'] == 1500, 'Groq seul: comportement inchangé')

# ── 26. Route de diagnostic ──
def health(c, *outcomes, reset=True):
    if reset:
        with A.app.app_context():
            A.AppSetting.query.filter_by(key='agent_health_last').delete(); A.db.session.commit()
    _open, sent = provider(*outcomes)
    with patch('urllib.request.urlopen', _open):
        return c.get('/api/ai/agent/health'), sent
r, sent = health(client, _Resp('pong'))
d = r.get_json()
check(r.status_code == 200 and set(d) == {'ok', 'provider', 'model', 'http_status', 'latency_ms', 'error'}, 'health admin: JSON attendu')
check(d['ok'] is True and d['provider'] == 'groq' and d['http_status'] == 200 and d['error'] is None and isinstance(d['latency_ms'], int),
      'health admin: valeurs attendues')
ping = sent[0]['payload']
check(ping['messages'] == [{'role': 'user', 'content': 'ping'}] and ping['max_tokens'] <= 50 and 'tools' not in ping, 'health: appel minimal')
r, sent = health(client, _Resp('pong'), reset=False)
check(r.status_code == 429 and not sent and r.get_json()['error'], 'health: 2e appel immédiat refusé, fournisseur non sollicité')
r, _ = health(client, http_error(401, leak))
d = r.get_json()
check(d['ok'] is False and d['http_status'] == 401 and 'Clé API' in d['error'] and FAKE_KEY not in r.get_data(as_text=True),
      'health: erreur 401 claire, sans clé')
check('Tester la connexion IA' in client.get('/assistant').get_data(as_text=True), 'bouton visible pour un admin')
staff_client = A.app.test_client()
staff_client.post('/login', data={'email': 'staff@imagine-events.com', 'password': 'staff123'})
r, sent = health(staff_client, _Resp('pong'))
check(r.status_code == 403 and not sent, 'health staff: 403')
check('Tester la connexion IA' not in staff_client.get('/assistant').get_data(as_text=True), 'bouton masqué pour le staff')

# ── 27. Récapitulatif IA : message précis ──
with A.app.app_context():
    evid = A.Event.query.first().id
A.app.logger.removeHandler(log_handler); log_stream = io.StringIO()
log_handler = logging.StreamHandler(log_stream); A.app.logger.addHandler(log_handler)
_open, _ = provider(lambda: http_error(413))
with patch('urllib.request.urlopen', _open):
    r = client.post(f'/recap/{evid}/ai')
check(r.status_code == 200 and 'Requête trop volumineuse' in r.get_data(as_text=True), 'recap: message issu du mapping commun')
check('[AI RECAP] erreur: ai_http_413' in log_stream.getvalue(), 'recap: erreur précise journalisée')
_open, _ = provider(_Resp('SYNTHESE TEST RECAP'))
with patch('urllib.request.urlopen', _open):
    r = client.post(f'/recap/{evid}/ai')
check('SYNTHESE TEST RECAP' in r.get_data(as_text=True), 'recap: génération réussie toujours affichée')

print(f'\n🎉 TOUS LES TESTS PASSENT ({ok} vérifications)')
