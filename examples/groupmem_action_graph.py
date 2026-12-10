"""Extract original action clauses and connect witnessed changes across a shared archive."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import islice
import re

from examples.groupmem_bridges import SEARCH_NOISE
from examples.groupmem_contrastive_previews_trial import interleave
from examples.groupmem_episode_index import FIRST_PERSON, normalized
from examples.groupmem_evidence_paths import artifact_links
from examples.groupmem_phase_revisions import PhaseRevisions
from examples.groupmem_state_writer import CONDITIONAL, NEGATED_COMMIT
from examples.groupmem_updates import COMMIT, REVISION, TENTATIVE, update_query
from quotemem_team.search import terms


ACTOR = {'nsubj', 'csubj', 'agent'}
OBJECT = {'dobj', 'obj', 'iobj', 'dative', 'nsubjpass', 'csubjpass', 'attr', 'oprd', 'prep', 'prt', 'acomp'}
GAP = re.compile(r'^(?:who|which (?:team|group|person|role|member))\b', re.I)
IDENTITY = re.compile(r'(?<!\w)(?:User_\d+|@[A-Za-z0-9][\w.-]+)', re.I)
SKIP = SEARCH_NOISE | {'be', 'do', 'have', 'will', 'should', 'would', 'could', 'need', 'get', 'team', 'phase',
                       'plan', 'status', 'project', 'work', 'task', 'issue', 'step', 'process', 'like', 'new', 'old'}
MAX_DEGREE = 10


@dataclass(frozen=True)
class Action:
    node: str
    verb: str
    evidence: tuple[int, int]
    predicate: tuple[int, int]
    actors: tuple
    objects: tuple
    actor_ids: frozenset[str]
    theme: frozenset[str]
    status: str
    conditional: bool

    def record(self):
        return {'source': self.node, 'verb': self.verb, 'evidence': self.evidence, 'predicate': self.predicate,
                'actors': self.actors, 'objects': self.objects, 'actor_ids': sorted(self.actor_ids),
                'theme': sorted(self.theme), 'status': self.status, 'conditional': self.conditional}


def bounds(token):
    return token.idx, token.idx + len(token.text)


def phrase(root):
    """Restrict an argument to its subtree within its own sentence."""
    tokens = [token for token in root.subtree if token.sent == root.sent]
    lo = min(token.idx for token in tokens)
    hi = max(token.idx + len(token.text) for token in tokens)
    return lo, hi


def subjects(verb):
    """Inherit a subject only for actual coordinated predicates."""
    local = [child for child in verb.children if child.dep_ in ACTOR]
    if local or verb.dep_ != 'conj' or verb.head.pos_ != 'VERB':
        return local
    return [child for child in verb.head.children if child.dep_ in ACTOR]


def assertive_status(verb, sentence):
    negated = any(child.dep_ == 'neg' for child in verb.children) or NEGATED_COMMIT.search(sentence)
    conditional = bool(CONDITIONAL.search(sentence))
    if negated:
        return 'negative', conditional
    if sentence.rstrip().endswith('?') or TENTATIVE.search(sentence):
        return 'proposed', conditional
    if conditional:
        return 'conditional', True
    if REVISION.search(sentence):
        return 'change wording', False
    if COMMIT.search(sentence):
        return 'commitment wording', False
    return 'statement', False


def extract(message, doc):
    """Create search keys from dependency relations, with exact source spans."""
    for verb in doc:
        if verb.pos_ != 'VERB' or verb.lemma_ in {'be', 'do', 'have', 'say', 'think', 'seem'}:
            continue
        sentence = verb.sent
        args = [child for child in verb.children if child.dep_ in OBJECT and child.pos_ != 'PUNCT']
        args = [child for child in args if child.dep_ != 'prep' or child.lemma_ not in {'in', 'on', 'at', 'by', 'from'}
                or any(gc.pos_ in {'NOUN', 'PROPN'} for gc in child.children)]
        objects = tuple(phrase(arg) for arg in args)
        theme = set().union(*(terms(message.text[a:b]) for a, b in objects)) - SKIP
        if not theme:
            continue
        actors = tuple(phrase(actor) for actor in subjects(verb))
        names = {match.casefold().lstrip('@') for a, b in actors for match in IDENTITY.findall(message.text[a:b])}
        if any(message.text[a:b].strip().casefold() == 'i' for a, b in actors):
            names.add(message.author.casefold())
        status, conditional = assertive_status(verb, sentence.text)
        yield Action(message.node, verb.lemma_, (sentence.start_char, sentence.end_char), bounds(verb), actors, objects,
                     frozenset(names), frozenset(theme), status, conditional)


class ActionGraph:
    def __init__(self, archive, entries):
        self.archive = archive
        self.index = archive.transcript
        self.entries = entries
        self.families = PhaseRevisions(archive).membership
        self.objects = defaultdict(list)
        self.by_node = defaultdict(list)
        self.references = defaultdict(list)
        self.links = {}
        self.actors = defaultdict(list)
        self.verbs = defaultdict(list)
        self.words = defaultdict(list)
        for i, row in enumerate(entries):
            self.by_node[row.node].append(i)
            self.verbs[row.verb].append(i)
            family = self.scope(row.node)
            for word in row.theme:
                self.objects[family, word].append(i)
                self.words[word].append(i)
            for actor in row.actor_ids:
                self.actors[actor].append(i)
            self.links[i] = artifact_links(self.quote(row))
            for link in self.links[i]:
                self.references[link].append(i)

    def quote(self, row):
        lo, hi = row.evidence
        return self.index.by_node[row.node].text[lo:hi]

    def scope(self, node):
        scope = self.archive.membership[node]
        return self.families.get(scope, scope)

    def candidates(self, query, asker, query_verbs, shown, seeds):
        focus = terms(query) - SKIP
        lexical = self.index.scores(focus)
        current = update_query(query)
        subject_ids = {name.casefold().lstrip('@') for name in IDENTITY.findall(query)}
        if asker and FIRST_PERSON.search(query):
            subject_ids.add(asker.casefold())
        title = f' {normalized(query)} '
        named = {self.families.get(key, key) for key, phrase in self.archive.phase_labels.items()
                 if len(phrase.split()) >= 2 and f' {phrase} ' in title}
        scope_votes = Counter(self.scope(node) for node in seeds[:24])
        seed_rank = {node: 1 / (1 + rank / 24) for rank, node in enumerate(seeds)}
        pool = {i for node in seeds for i in self.by_node.get(node, ())}
        for word in focus:
            pool.update(self.words[word])
        for name in subject_ids:
            pool.update(self.actors[name])
        for verb in query_verbs - SKIP:
            pool.update(self.verbs[verb])
        if not focus:
            return [], [], {}
        weights = self.index.term_weights
        mass = sum(weights.get(word, 0) for word in sorted(focus)) or 1

        def score(i):
            action = self.entries[i]
            node = action.node
            strength = sum(weights[word] for word in sorted(action.theme & focus)) / mass
            residency = self.scope(node)
            location = 0.25 * (residency in named) + 0.04 * min(scope_votes[residency], 5)
            actor = 0.33 * bool(action.actor_ids & subject_ids) + 0.06 * bool(GAP.search(query) and action.actors)
            if subject_ids and action.actor_ids and not (action.actor_ids & subject_ids):
                actor -= 0.07
            version = 0.12 * (current and action.status == 'change wording')
            term = 0.15 * bool(action.verb in query_verbs)
            prior = 0.11 * seed_rank.get(node, 0.0)
            return strength + location + actor + version + term + prior + 0.19 * lexical.get(node, 0) / mass

        scored = {i: score(i) for i in sorted(pool) if self.entries[i].node not in shown}
        ordered = sorted(scored, key=lambda i: (-scored[i], i))
        direct = list(islice(dict.fromkeys(self.entries[i].node for i in ordered), 120))
        paths = {}
        for i in ordered[:30]:
            lead = self.entries[i]
            for j, reason in self.neighbors(i):
                other = self.entries[j]
                if other.node in shown:
                    continue
                target = scored.get(j)
                if target is None:
                    target = score(j)
                weight = 0.45 * scored[i] + 0.55 * target + 0.17 * (reason == 'reply')
                if current and other.status == 'change wording' and self.index.by_node[other.node].time > self.index.by_node[lead.node].time:
                    weight += 0.15
                if other.node not in paths or weight > paths[other.node][0]:
                    paths[other.node] = weight, i, j, reason
        linked = sorted(paths, key=lambda node: (-paths[node][0], node))[:120]
        evidence = {node: {'first': self.entries[paths[node][1]].record(),
                           'second': self.entries[paths[node][2]].record(), 'edge': paths[node][3]}
                    for node in linked[:26]}
        return direct, interleave(direct, linked)[:120], evidence

    def neighbors(self, i):
        lead = self.entries[i]
        topic = self.scope(lead.node)
        weights, item = self.index.term_weights, self.index.by_node[lead.node]
        distinctive = [word for word in lead.theme if 2 <= len(self.objects[topic, word]) <= 30]
        distinctive.sort(key=lambda word: (-weights.get(word, 0), word))
        candidates = set()
        for word in distinctive[:4]:
            candidates.update(self.objects[topic, word])
        for link in self.links[i]:
            if len(self.references[link]) <= 32:
                candidates.update(self.references[link])
        direct = {m.node for m in self.index.children[item.node] if m.channel == item.channel and m.time > item.time}
        parent = self.index.by_node.get(item.parent)
        if parent is not None and parent.channel == item.channel and parent.time < item.time:
            direct.add(parent.node)
        for node in direct:
            candidates.update(self.by_node[node])
        ranked = []
        for j in candidates:
            other = self.entries[j]
            if other.node == lead.node:
                continue
            shared = sorted(other.theme & lead.theme)
            reference = set(self.links[i]) & set(self.links[j])
            verified_link = any(2 <= len(self.references[url]) <= 32 for url in reference)
            if other.node in direct and (shared or lead.verb == other.verb):
                edge = 'reply'
            elif verified_link:
                edge = 'artifact'
            elif self.scope(other.node) == topic and len(shared) >= 2:
                edge = 'shared object wording'
            else:
                continue
            strength = sum(weights.get(word, 0) for word in shared)
            ranked.append((edge != 'reply', -strength, abs((self.index.by_node[other.node].time - item.time).total_seconds()), j, edge))
        return [(entry[3], entry[4]) for entry in sorted(ranked)[:MAX_DEGREE]]
