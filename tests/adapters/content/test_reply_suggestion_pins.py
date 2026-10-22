import copy
from dataclasses import replace

import pytest

from relationship_quest_chat.adapters.content.compiled_repository import CompiledContentRepository
from relationship_quest_chat.application.errors import ContentReleaseInvalid
from relationship_quest_chat.content_cli.compiler import AggregateCompiler
from relationship_quest_chat.content_cli.loader import load_data_tree
from relationship_quest_chat.domain.content.aggregates import GenerationModelConfigSelection
from tests.support.content import ACTIVE_CH1_UID, ACTIVE_CHARACTER_UID
from tests.support.paths import DATA_DIR


@pytest.fixture(scope='module')
def compiled():
    return AggregateCompiler(DATA_DIR).compile(
        load_data_tree(DATA_DIR), GenerationModelConfigSelection.defaults()
    )


@pytest.mark.parametrize('mismatch', ['role', 'model', 'frame'])
def test_decoder_rejects_inconsistent_recommendation_pins(compiled, mismatch):
    content = CompiledContentRepository(compiled).run_content(
        character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID,
        locale="ko"
    )
    generation = next(p for p in compiled.generation_profiles
                      if p.revision == content.generation.revision)
    payload = copy.deepcopy(generation.payload)
    if mismatch == 'role':
        payload['promptRoles']['replySuggestions']['promptVersion'] = 'wrong-v1'
    elif mismatch == 'model':
        payload['modelConfigs']['reply_suggester'] = payload['modelConfigs']['dialogue']
    else:
        payload['promptFrame'].pop('replySuggestions')
    broken = replace(compiled, generation_profiles=tuple(
        replace(p, payload=payload) if p.revision == generation.revision else p
        for p in compiled.generation_profiles
    ))
    with pytest.raises(ContentReleaseInvalid, match='recommendation'):
        CompiledContentRepository(broken).run_content(
            character_uid=ACTIVE_CHARACTER_UID, chapter_uid=ACTIVE_CH1_UID,
            locale="ko"
        )
