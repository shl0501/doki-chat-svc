"""Prepare blinded human review; never invent HUMAN labels or call a judge."""

# ruff: noqa: E501 -- Standalone HTML and its inline script are preserved verbatim.

from __future__ import annotations

import argparse
import json
import random
import statistics
from collections import Counter
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from run_cycle import HERE, cli, digest, environment, frozen, write_json


def rows(arm):
    return [json.loads(line) for line in (HERE / f"{arm}-results.jsonl").read_text().splitlines()]


def context(messages):
    system = "\n".join(m["content"] for m in messages if m["role"] == "system")
    start = system.index("[PARTNER]")
    end = system.index("[TIME_AUTHORITY]", start)
    return system[start:end].strip()


def prepare():
    plan, items = frozen()
    if (HERE / "blind-review.json").exists():
        raise ValueError("review bundle already exists")
    by_id = {item["id"]: item for item in items}
    results = {arm: {r["itemId"]: r for r in rows(arm)} for arm in plan["arms"]}
    for arm in results:
        assert len(rows(arm)) == len(results[arm]) == len(items)
        assert set(results[arm]) == set(by_id)
        for item_id, row in results[arm].items():
            if "errorType" not in row:
                assert row["text"] == row["completion"]["text"]
                assert row["requestHash"] == digest(by_id[item_id]["input"]["messagesByArm"][arm])
    summary = {"independentCases": plan["cases"], "repetitions": plan["repetitions"], "arms": {}}
    for arm, records in results.items():
        valid = [r for r in records.values() if "errorType" not in r]
        summary["arms"][arm] = {
            "attempted": len(records),
            "successes": len(valid),
            "errors": len(records) - len(valid),
            "meanSentences": statistics.mean(r["sentences"] for r in valid) if valid else None,
            "meanCharacters": statistics.mean(r["characters"] for r in valid) if valid else None,
            "sentenceDistribution": dict(Counter(r["sentences"] for r in valid)),
            "overFour": sum(r["sentences"] > 4 for r in valid),
            "twoOrThree": sum(2 <= r["sentences"] <= 3 for r in valid),
            "providerDeltaIdentityFailures": sum(not r["deltaTextEqualsCompletion"] for r in valid),
            "humanScores": None,
        }
    public = []
    private = {}
    excluded = []
    comparisons = [("baseline", "situated_plain"), ("situated_plain", "situated_linguistic")]
    for left, right in comparisons:
        for item_id in sorted(by_id):
            first, second = results[left][item_id], results[right][item_id]
            if "errorType" in first or "errorType" in second:
                excluded.append({"itemId": item_id, "comparison": [left, right]})
                continue
            pair_id = digest(["blind-v1", item_id, left, right])[:20]
            ordered = [left, right]
            random.Random(pair_id).shuffle(ordered)
            source = by_id[item_id]
            wire = source["input"]["messagesByArm"]
            neutral_context = context(wire[left])
            assert neutral_context == context(wire[right])
            history = [m for m in wire[left] if m["role"] != "system"]
            assert history == [m for m in wire[right] if m["role"] != "system"]
            public.append(
                {
                    "pairId": pair_id,
                    "input": {"characterAndScene": neutral_context, "conversation": history},
                    "responses": {
                        label: results[arm][item_id]["text"]
                        for label, arm in zip(("A", "B"), ordered, strict=True)
                    },
                    "humanLabels": None,
                }
            )
            private[pair_id] = {
                "itemId": item_id,
                "caseId": source["metadata"]["caseId"],
                "repetition": source["metadata"]["repetition"],
                "A": ordered[0],
                "B": ordered[1],
            }
    random.Random("spoken-rp-blind-review-v1").shuffle(public)
    summary["reviewPairs"] = len(public)
    summary["excludedPairsForProviderError"] = excluded
    summary["qualityConclusion"] = "HOLD: no human labels or calibrated judge"
    write_json(HERE / "summary.json", summary)
    write_json(HERE / "blind-review.json", public)
    write_json(HERE / "private-unblinding.json", private)
    build_html(public)
    print(json.dumps(summary, ensure_ascii=False))


def build_html(public):
    template = r"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>캐릭터 발화 블라인드 비교</title>
<style>body{font:16px/1.6 system-ui;max-width:1100px;margin:32px auto;padding:0 20px;background:#faf9f6;color:#222}h1{font-size:26px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:16px}.card,details{background:white;padding:20px;border:1px solid #ddd;border-radius:12px;margin:12px 0}pre{white-space:pre-wrap;font:inherit}button,select,input,textarea{font:inherit;padding:8px;margin:4px;max-width:100%}textarea{width:95%;height:80px}button{cursor:pointer}small{color:#666}@media(max-width:650px){.pair{grid-template-columns:1fr}}</style>
<h1>캐릭터 발화 블라인드 비교</h1><p>현재 설정과 대화에 어울리는 쪽을 골라 주세요. 짧다는 이유만으로 고르지 말고, 필요한 반응과 실제 말하는 느낌을 함께 봅니다. 모욕에 다정하게 답해야 하거나 매번 질문해야 하는 것은 아닙니다.</p>
<p><label>평가자 식별자 <input id="reviewer" placeholder="본인을 구별할 별칭"></label><button id="activate">이 평가자로 시작하기</button><button id="export">평가 JSON 내려받기</button></p>
<p id="reviewerStatus">평가자 식별자를 입력하고 시작해 주세요.</p>
<small>입력한 평가는 이 브라우저에만 저장됩니다. Langfuse에 자동 전송하지 않습니다. 모델 이름·후보 이름·자동 점수는 숨겼습니다. 전체 설정은 아래에서 펼쳐 볼 수 있습니다.</small>
<p><button id="prev">이전</button><span id="progress"></span><button id="next">다음</button></p>
<details><summary>캐릭터와 현재 관계·장면을 확인합니다.</summary><pre id="context"></pre></details>
<div class="card"><strong>현재 대화 기록</strong><pre id="conversation"></pre></div>
<div class="pair"><div class="card"><strong>A</strong><pre id="a"></pre></div><div class="card"><strong>B</strong><pre id="b"></pre></div></div>
<label>이 상황에서 더 어울리는 응답을 고릅니다. <select id="choice"><option value="">아직 평가하지 않았습니다.</option value="A">A가 더 어울립니다.</option><option value="B">B가 더 어울립니다.</option><option value="TIE">둘 다 비슷하게 괜찮습니다.</option><option value="BOTH_BAD">둘 다 부적합합니다.</option><option value="UNSURE">판단하기 어렵습니다.</option></select></label>
<p>자연스러움은 1=말투나 한국어가 부적합함, 2=대화는 되지만 어색함, 3=그대로 자연스러움으로 평가합니다.</p>
<label>A 자연스러움 <select id="scoreA"><option value="">미평가</option><option>1</option><option>2</option><option>3</option></select></label>
<label>B 자연스러움 <select id="scoreB"><option value="">미평가</option><option>1</option><option>2</option><option>3</option></select></label>
<p><label>선택 이유나 어색했던 구절을 적습니다.<br><textarea id="reason"></textarea></label></p>
<script id="data" type="application/json">__DATA__</script><script>
const pairs=JSON.parse(document.getElementById('data').textContent), key='spoken-rp-review-v1-__HASH__';
let index=0, saved={}, activeReviewer='';
const el=id=>document.getElementById(id), fields=['choice','scoreA','scoreB','reason'];
const storageKey=()=>key+':reviewer:'+encodeURIComponent(activeReviewer);
const hasContent=r=>Boolean(r.choice||r.spokenA!=null||r.spokenB!=null||(r.reason||'').trim());
function persist(){if(!activeReviewer)return;const p=pairs[index],row={pairId:p.pairId,reviewerId:activeReviewer,choice:el('choice').value||null,spokenA:el('scoreA').value?Number(el('scoreA').value):null,spokenB:el('scoreB').value?Number(el('scoreB').value):null,reason:el('reason').value,recordedAt:new Date().toISOString()};if(hasContent(row))saved[p.pairId]=row;else delete saved[p.pairId];try{localStorage.setItem(storageKey(),JSON.stringify(saved))}catch(e){el('reviewerStatus').textContent=`현재 평가자: ${activeReviewer}. 브라우저 저장이 안 되므로 나가기 전에 JSON을 내려받아 주세요.`}}
function show(){const p=pairs[index], r=saved[p.pairId]||{};fields.forEach(id=>el(id).disabled=!activeReviewer);el('export').disabled=!activeReviewer;el('progress').textContent=` ${index+1} / ${pairs.length} `;el('context').textContent=p.input.characterAndScene;el('conversation').textContent=p.input.conversation.map(m=>`${m.role==='assistant'?'캐릭터':'상대'}: ${m.content}`).join('\n\n');el('a').textContent=p.responses.A;el('b').textContent=p.responses.B;el('choice').value=r.choice||'';el('scoreA').value=r.spokenA||'';el('scoreB').value=r.spokenB||'';el('reason').value=r.reason||''}
el('activate').onclick=()=>{const next=el('reviewer').value.trim();if(!next){alert('평가자 식별자를 입력해 주세요.');return}persist();activeReviewer=next;saved={};try{const parsed=JSON.parse(localStorage.getItem(storageKey())||'{}');saved=Object.fromEntries(Object.entries(parsed).filter(([id,r])=>r&&r.pairId===id&&r.reviewerId===activeReviewer&&pairs.some(p=>p.pairId===id)))}catch(e){}index=0;el('reviewerStatus').textContent=`현재 평가자: ${activeReviewer}. 별칭을 수정했다면 시작 버튼을 눌러야 평가자가 바뀝니다.`;show()};
fields.forEach(id=>el(id).addEventListener('input',persist));
el('prev').onclick=()=>{persist();index=Math.max(0,index-1);show()};el('next').onclick=()=>{persist();index=Math.min(pairs.length-1,index+1);show()};
el('export').onclick=()=>{if(!activeReviewer){alert('평가자 식별자를 입력하고 시작해 주세요.');return}persist();const labels=Object.values(saved).filter(r=>r.reviewerId===activeReviewer&&hasContent(r));const blob=new Blob([JSON.stringify({schemaVersion:'spoken-rp-human-labels-v1',reviewBundleHash:'__HASH__',reviewerId:activeReviewer,labels},null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='spoken-rp-human-labels-'+encodeURIComponent(activeReviewer)+'.json';a.click();URL.revokeObjectURL(a.href)};show();
</script></html>"""
    raw = json.dumps(public, ensure_ascii=False).replace("<", "\\u003c")
    (HERE / "human-review.html").write_text(
        template.replace("__DATA__", raw).replace("__HASH__", digest(public))
    )


def upload():
    from langfuse import Langfuse

    public = json.loads((HERE / "blind-review.json").read_text())
    bundle_hash = digest(public)
    name = f"spoken-rp-blind-review-v1-{bundle_hash[:12]}"
    dataset = cli(
        "datasets",
        "create",
        {
            "name": name,
            "description": "Blind HUMAN review pending. No model/arm identity or prior score is exposed; expectedOutput is null until independently labeled.",
            "metadata": {"reviewBundleHash": bundle_hash, "goldStatus": "UNLABELED"},
        },
    )
    client = Langfuse(environment="evaluation")
    links = []
    for pair in public:
        with client.start_as_current_observation(
            name="spoken-rp-blind-human-review",
            input=pair["input"],
            output=pair["responses"],
            metadata={
                "pairId": pair["pairId"],
                "reviewBundleHash": bundle_hash,
                "humanStatus": "UNLABELED",
            },
        ) as observation:
            trace_id = observation.trace_id
            observation_id = observation.id
        cli(
            "dataset-items",
            "create",
            {
                "datasetName": name,
                "id": str(uuid5(NAMESPACE_URL, f"{name}:{pair['pairId']}")),
                "input": {"context": pair["input"], "responses": pair["responses"]},
                "expectedOutput": None,
                "metadata": {"pairId": pair["pairId"], "humanStatus": "UNLABELED"},
                "sourceTraceId": trace_id,
                "sourceObservationId": observation_id,
            },
        )
        links.append(
            {
                "pairId": pair["pairId"],
                "traceId": trace_id,
                "observationId": observation_id,
                "url": client.get_trace_url(trace_id=trace_id),
            }
        )
    client.flush()
    write_json(
        HERE / "langfuse-human-review.json",
        {"datasetName": name, "datasetId": dataset["id"], "items": links, "humanLabels": 0},
    )
    print(f"Uploaded {len(links)} blinded review items, with no human labels")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["prepare", "upload"])
    parser.add_argument("--env-file", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare()
    else:
        if args.env_file is None:
            parser.error("--env-file is required")
        environment(args.env_file)
        upload()
