# Fleet configuration audit

로컬 저장소를 읽기 전용으로 대조한 결과이며 실제 운영 배포 상태를 조회한 것은 아니다. infra와 deployments 파일은 수정하지 않았다.

- `infra/terraform/envs/prod/20-platform/tier.tf`: v2는 desired_count2, autoscale_max6이며 Chat만1vCPU/2GiB를 지정한다. 이는 설정값이고 검증된 동시 통화 수가 아니다.
- `infra/terraform/modules/_base/fargate-service/service.tf`: CPU 평균 기반 target tracking만 확인됐다. SSE 점유·준비 요청·DB 대기·종료 관찰자 수로 확장하는 신호는 이 코드에 없다.
- `infra/terraform/modules/_base/fargate-service/routing.tf`: 대상 프로토콜 HTTP, deregistration_delay30초다. 장기 연결의 drain과 이미 수락한 생성의 종료 시간은 별도 검증해야 한다. 이 값만으로60초 provider 작업이 안전하게 drain된다고 볼 수 없다.
- `deployments/deployments/prod/{chat-svc,api-svc}.yaml`: 로컬 파일은 image/revision 승격 계약이며 값이 비어 있다. 이를 실제 운영 replica 수나 배포 버전의 근거로 삼지 않는다.

API와 Chat에 추가한 fleet 계산기는 정상 replica뿐 아니라 surge와 종료 대기 중인 프로세스를 합산한다. DB pool/overflow, provider 슬롯, queue payload, API control 실행 총량을 예산에 포함한다. 이 계산과 실제 프로세스 설정 대조는 잘못된 자원 선언을 차단하는 수단이다. 연결 분산 편차, HTTP 연결 재사용, RSS/FD 실측 및 replica loss 시험은 여전히 별도의 검증이다.

최종 배포안은 측정된 C_operating과 분산 편차를 넣고 복제본 하나를 잃은 상태에서도 목표 S를 감당하는지 확인해야 한다. CPU-only 정책이나 기본100슬롯을 근거로1000통화를 승인하지 않는다. 원격 반영 전에 이 결과와 역할별 실제 배포 설정을 함께 검토해야 한다.
