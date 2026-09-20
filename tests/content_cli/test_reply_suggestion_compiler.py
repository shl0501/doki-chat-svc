"""추천 역할은 실제 bundle에 있을 때만 immutable generation profile에 포함한다."""

import copy

import pytest

from relationship_quest_chat.content_cli.compiler import AggregateCompileError, _generation_profile
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import (
    GenerationModelConfigSelection,
    aggregate_revision,
    canonical_hash,
)
from tests.support.paths import DATA_DIR

MODEL = 'reply-suggester-gemini-3-5-flash-lite-native-minimal-v1'
NEW = 'lee-seoyeon-first-meeting-cafe-r20'
OLD = 'lee-seoyeon-first-meeting-cafe-r19'


def material(bundle_revision, *, mutate=None):
    definitions = {(x.kind, x.revision): copy.deepcopy(x.payload)
                   for x in load_data_tree(DATA_DIR).definitions}
    if mutate:
        mutate(definitions)
    selection = GenerationModelConfigSelection.defaults()
    selected = {role: definitions['model_config', rev] for role, rev in selection.by_role()}
    bundle = definitions['split_prompt_bundle', bundle_revision]
    return _generation_profile(
        definitions=definitions, frame_revision=bundle['frameRevision'],
        bundle_revision=bundle_revision, selected_payloads=selected, model_configs=selection,
    ), definitions, selected


def test_authored_recommendation_role_model_and_provenance_are_pinned():
    profile, definitions, _ = material(NEW)
    assert profile.payload['promptRoles']['replySuggestions'] == (
        definitions['split_prompt_bundle', NEW]['replySuggestions']
    )
    assert profile.payload['modelConfigs']['reply_suggester']['configVersion'] == MODEL
    assert ('model_config', MODEL) in profile.sources


def test_old_profile_payload_and_identity_remain_exactly_unchanged():
    profile, definitions, selected = material(OLD)
    bundle = definitions['split_prompt_bundle', OLD]
    expected = {
        'promptFrame': definitions['prompt_frame', bundle['frameRevision']],
        'promptRoles': {key: bundle[key] for key in (
            'dialogue', 'assessment', 'finalDialogue', 'compilerOptions')},
        'modelConfigs': selected,
    }
    assert profile.payload == expected
    assert profile.payload_hash == canonical_hash(expected)
    sources = tuple(sorted({('prompt_frame', bundle['frameRevision']),
                            ('split_prompt_bundle', OLD),
                            *(('model_config', rev) for _, rev in
                              GenerationModelConfigSelection.defaults().by_role())}))
    assert profile.sources == sources
    assert profile.revision == aggregate_revision(sources)


def test_new_role_requires_matching_frame_block():
    def mutate(definitions):
        definitions['prompt_frame', 'split-frame-r5-v32'].pop('replySuggestions')
    with pytest.raises(AggregateCompileError, match='replySuggestions'):
        material(NEW, mutate=mutate)


def test_free_chat_keeps_optional_role_independent_of_null_assessment():
    profile, _, _ = material('lee-seoyeon-video-call-r14')
    assert profile.payload['promptRoles']['assessment'] is None
    assert profile.payload['promptRoles']['finalDialogue'] is None
    assert profile.payload['promptRoles']['replySuggestions']
