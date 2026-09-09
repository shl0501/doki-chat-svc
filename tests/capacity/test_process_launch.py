"""Unknown inventory labels must never silently launch an assessment worker."""
from pathlib import Path

import pytest

from scripts.capacity.runtime import process_launch


@pytest.mark.parametrize('role,module,source', [
    ('fake', 'fake_provider', '/chat'), ('chat', 'chat_server', '/chat'),
    ('api', 'api_server', '/api'), ('worker0', 'chat_worker', '/chat'),
    ('worker12', 'chat_worker', '/chat'),
])
def test_explicit_supported_process_launch(role, module, source):
    assert process_launch(role, chat=Path('/chat'), api=Path('/api')) == (module, Path(source))


@pytest.mark.parametrize('role', ['api-http-0', 'api-control', 'worker', 'worker-1', 'unexpected'])
def test_unknown_process_launch_fails_closed(role):
    with pytest.raises(ValueError, match='unknown process role'):
        process_launch(role, chat=Path('/chat'), api=Path('/api'))
