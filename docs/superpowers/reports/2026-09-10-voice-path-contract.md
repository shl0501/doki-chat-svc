# 음성 경로의 코드 계약 확인

로컬 streaming-gateway `c4c18570e8e194e0b78264c041b3f425ca75acf9`, voice-service `67fbc0cb3e9d8b7c065ea23b20538898b972f5d3`, frontend 기준 `586baecac9b3c776f2433f8fad62e57f5aeac5d3`을 읽기 전용으로 확인했다. 실제 배포 설정이나 1,000개 WebRTC 연결을 확인한 결과는 아니다.

현재 제품 경로는 voice-service가 발화 설정을 준비하고 Redis의 client→gateway session 매핑을 조회한 뒤 gateway에 cue를 제출하는 방식이다. Gateway가 HTTP 스트리밍으로 PCM을 가져와 WebRTC 오디오로 전달한다. iOS는 recvOnly audio transceiver를 사용한다. 사용자 발화는 이 WebRTC 마이크 스트림으로 전송하지 않는다. 따라서 기존 영상 재생 설명만으로 음성 부하를 계산할 수 없다.

- voice-service `server/application/delivery/pull-dispatch.mjs`: PCM은 s16le·mono이며 sample rate는 준비된 발화 설정을 따른다. Cue에 원래 idempotency key를 전달한다.
- gateway `src/rtc_gateway/media/audio_track.py`: 출력은 48kHz stereo s16, 960 sample/20ms이며 Opus 인코더로 전달된다. 음성이 없는 동안에도 무음 프레임을 보낸다. SSE idle 연결 유지 비용과 WebRTC idle 비용이 같다고 가정할 수 없다.
- gateway `config.py`/`fleet.py`: 기본 heartbeat 5초·매핑 TTL 20초다. 죽은 세션 매핑은 TTL만큼 남을 수 있다. 이 TTL은 generation lease나 통화 시간 제한이 아니다.
- gateway `session/state.py`/`session/transport.py`: 연결 소실 후 기본 grace는 60초다. 프로세스 drain 기본값은 별도의 30초다.
- voice-service `server/adapters/outbound/gateway/http-client.mjs`: cue/flush 요청 제한은 기본 5초다. `GATEWAY_INTERNAL_URL` override는 단일 인스턴스용이므로 다중 gateway에서 instance별 라우팅을 덮어쓰지 않는지 확인해야 한다.
- iOS `VideoCallView.swift`: 화면 이탈과 결과 수신 시 음성 재생을 중단하고 voice session을 닫는다. `RtcVoiceSession.connect()`의 await 도중 close가 발생하는 경합과 재연결 후속 작업의 경합을 추가로 재현·수정했다. 격리 frontend `89ce583`/`07a7671`의 Simulator 테스트가 통과했다. 실제 재생 시험과는 구분한다.

SSE 수용량 결과는 실제 WebRTC, 20ms 오디오 pacing, TTS 동시 발화, TURN 대역폭/FD, 매핑 만료, gateway 손실 뒤 재연결 시험을 대체하지 않는다. 실제 제공자 호출 없이 확인한 코드 계약이며 음성 출시 gate는 미검증 상태다.
