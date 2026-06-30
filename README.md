# High-Tech FAQ Chatbot

Projet chatbot FAQ sans LLM generatif. Le systeme lit les questions et reponses depuis un fichier Excel, cherche les FAQ les plus proches avec BM25 + embeddings semantiques, puis retourne directement une reponse existante dans la FAQ.

## Fonctionnalites

- Chatbot public pour les utilisateurs.
- Back office reserve a l'admin.
- Ajout, modification et suppression de FAQ depuis le back office.
- Historique des questions posees par les utilisateurs.
- Top 3 FAQ proches affichees sous forme de suggestions.
- Support du fichier Excel multilingue: francais, anglais et arabe.
- Detection de la langue de la question utilisateur.
- Reponse dans la meme langue si la colonne correspondante existe dans l'Excel.
- Fallback si la question ne correspond pas au contenu de l'ecole.

## Installation

Depuis le dossier du projet:

```powershell
cd C:\Users\KawtarChakir\Documents\Codex\2026-05-18\ht_chatbot
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Si le modele semantique n'est pas encore telecharge:

```powershell
python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"
```

## Lancement

```powershell
python server.py
```

Application publique:

```text
http://127.0.0.1:8000
```

Back office admin:

```text
http://127.0.0.1:8000/admin.html
```

Identifiants par defaut:

```text
Utilisateur: admin
Mot de passe: admin123
```

Pour changer les identifiants:

```powershell
$env:ADMIN_USERNAME="admin"
$env:ADMIN_PASSWORD="votre-mot-de-passe"
python server.py
```

## Fichier FAQ

Le fichier utilise par defaut est:

```text
data/hightech_faq.xlsx
```

Le format Excel actuel supporte ces colonnes:

```text
faq_id
category
question_fr
question_en
question_ar
answer_fr
answer_en
answer_ar
tags
source
```

Le code reste compatible avec l'ancien format:

```text
faq_id
category
question
answer
tags
language
document_type
source
```

Pour utiliser un autre fichier Excel:

```powershell
$env:FAQ_XLSX_PATH="C:\Users\KawtarChakir\Downloads\hightech_faq.xlsx"
python server.py
```

Pour choisir la langue principale lue depuis un Excel multilingue:

```powershell
$env:FAQ_LANGUAGE="fr"
python server.py
```

## Back Office

Le back office permet de:

- voir toutes les FAQ;
- chercher par mot-cle;
- filtrer par categorie;
- ajouter une FAQ;
- modifier une FAQ;
- supprimer une FAQ;
- voir les questions posees par les utilisateurs.
- voir les questions sans reponse fiable et les traductions manquantes.

Les questions utilisateurs sont enregistrees dans:

```text
data/user_questions.json
```

Depuis cette liste, l'admin peut reprendre une question utilisateur et creer une nouvelle FAQ. Chaque question garde aussi le statut de review (`faq_gap`, `translation_missing`, `answered`), la langue detectee et les top FAQ proposees au user.

## API

```text
GET  /api/health
POST /api/chat
POST /api/admin/login
POST /api/admin/logout
GET  /api/categories
GET  /api/faqs
POST /api/faqs
PUT  /api/faqs/{faq_id}
DELETE /api/faqs/{faq_id}
GET  /api/user-questions
DELETE /api/user-questions/{question_id}
```

Exemple de requete chatbot:

```powershell
$body = @{ question = "how much for inscription ?" } | ConvertTo-Json
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/chat" -Method Post -ContentType "application/json" -Body $body
```

## Pipeline de Recherche

```text
Question utilisateur
        |
        v
Detection de langue
        |
        v
Extraction de tags semantiques depuis les tags FAQ
        |
        v
Recherche parallele
  - BM25 lexical
  - Embeddings semantiques MiniLM
        |
        v
Fusion RRF des rankings
        |
        v
Reranking leger
  - alignement lexical
  - signal frais / cout
  - filtre annee
        |
        v
Top 3 FAQ + reponse dans la langue detectee
```

Details:

- BM25 travaille sur les questions, les tags et les reponses.
- Le semantic search utilise `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
- La fusion RRF utilise `RRF_K=10` par defaut.
- Les 15 meilleurs candidats sont gardes avant le reranking final.
- Les indexes FAQ sont caches en memoire.
- Les embeddings sont stockes dans une base SQLite locale: `data/vector_db.sqlite3`.
- Aucun LLM generatif et aucune cle API ne sont necessaires.

## Variables utiles

```powershell
$env:DEBUG_SEARCH="1"
$env:SEMANTIC_SEARCH="1"
$env:SEMANTIC_LOCAL_ONLY="1"
$env:RRF_K="10"
$env:RRF_CANDIDATE_LIMIT="15"
$env:MATCH_CONFIDENCE_MIN="0.60"
$env:MATCH_CONFIDENCE_RRF_WEIGHT="0.45"
$env:MATCH_CONFIDENCE_SEMANTIC_WEIGHT="0.35"
$env:MATCH_CONFIDENCE_LEXICAL_WEIGHT="0.20"
$env:BROAD_QUERY_ROOT_MIN_COUNT="3"
$env:BROAD_QUERY_ROOT_MIN_RATIO="0.50"
$env:BROAD_QUERY_MIN_DISTINCT_DETAILS="2"
$env:BROAD_QUERY_MAX_TOP_SCORE_GAP="0.20"
$env:BROAD_QUERY_MAX_SINGLE_WINNER_SCORE="0.92"
$env:FAQ_LANGUAGE="fr"
python server.py
```

Pour desactiver les logs detailles:

```powershell
$env:DEBUG_SEARCH="0"
python server.py
```

## Notes

- Le chatbot ne genere pas de nouvelles reponses.
- Il retourne uniquement des reponses presentes dans l'Excel.
- Si aucune FAQ fiable n'est trouvee, le chatbot affiche les top FAQ proches et le backoffice marque la question comme `faq_gap`.
- Si la FAQ existe mais que la reponse manque dans la langue du user, le backoffice marque la question comme `translation_missing`.
- Pour que l'anglais et l'arabe fonctionnent bien, les colonnes `answer_en` et `answer_ar` doivent etre remplies.
