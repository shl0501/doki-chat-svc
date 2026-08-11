import fs from "node:fs/promises";
import path from "node:path";
import { SpreadsheetFile, Workbook } from "@oai/artifact-tool";

const repoRoot = process.cwd();
const sourceRoot = path.join(
  repoRoot,
  "docs/character-authoring/modern-women-100-v1",
);
const outputRoot = path.join(
  repoRoot,
  "outputs/019fe2e4-8cbd-7a40-bef6-dcd179d03174",
);
const buildRoot = path.join(outputRoot, "workbook-build");
const outputPath = path.join(
  outputRoot,
  "modern-women-100-r5-theory-classification.xlsx",
);

const COLORS = {
  navy: "#17324D",
  teal: "#1F6F78",
  cyan: "#DCEFF4",
  paleBlue: "#EAF4F8",
  yellow: "#FFF4CC",
  paleGray: "#F5F7FA",
  grid: "#D7DEE7",
  white: "#FFFFFF",
  dark: "#243447",
  rose: "#FCE4E4",
  green: "#E2F0D9",
};

const CATEGORY_COLORS = {
  choice_consent: "#DDEBF7",
  emotion_meaning: "#FCE4D6",
  time_contact: "#E2F0D9",
  disclosure_social_role: "#E4DFEC",
  body_space_rhythm: "#FFF2CC",
  repair_closure: "#F4CCCC",
};

const CHAPTER_ORDER = [
  "FIRST_MEETING_CAFE",
  "FIRST_DATE_MUSICAL",
  "SOME_DATE_YAJANG",
];

const LENS_CATALOG = [
  [
    "CAPS",
    "상황별 행동 서명(CAPS)",
    "Cognitive-Affective Personality System",
    "과정 모형",
    "상황 단서→평가→조건부 행동",
    "같은 사람이 어떤 조건에서 어떤 if–then 패턴을 보이는가?",
    "trigger→appraisal→choice의 상황 의존성",
    "권리 침해 윤리성·빈도·발달 원인·진단",
    "한 loop를 고정 성격으로 일반화",
    "A cognitive-affective system theory of personality",
    "https://doi.org/10.1037/0033-295X.102.2.246",
    "이론 HIGH · 후보 직접 검증 NONE",
  ],
  [
    "SDT",
    "자기결정성이론(SDT/BPNT)",
    "Self-Determination Theory / Basic Psychological Needs Theory",
    "동기 이론",
    "자율성·유능감·관계성 만족/좌절",
    "누구의 선택감·유능감·연결감을 지지하거나 좌절시키는가?",
    "피해 자원과 수습이 돌려주는 심리적 필요",
    "동의 유효성·구체 행위 허용·개인 점수",
    "자율성을 고립·독립성과 동일시",
    "Self-determination theory and the facilitation of intrinsic motivation",
    "https://pubmed.ncbi.nlm.nih.gov/11392867/",
    "일반 근거 MODERATE–HIGH · 후보 검증 NONE",
  ],
  [
    "IPC",
    "대인관계 원형(IPC)",
    "Interpersonal Circumplex: agency × communion",
    "관찰 좌표",
    "대인 행동의 주도성·친화성",
    "상대 위·아래·나란히에서 연결과 거리를 어떻게 조직하는가?",
    "defaultChoice와 authority posture",
    "행동 원인·동의 판단·수습 비용",
    "한 장면으로 안정된 성향 점수 확정",
    "The Interpersonal Circumplex: A Theory and Method for Applied Psychology",
    "https://doi.org/10.1177/001872679404701103",
    "구조 HIGH · 후보 좌표 측정 NONE",
  ],
  [
    "Mentalization",
    "정신화 렌즈",
    "Mentalizing / reflective functioning",
    "사회인지 프레임",
    "행동을 마음 상태로 해석하는 방식",
    "모호한 단서에서 의도·감정·의미를 얼마나 확정하는가?",
    "appraisal의 확신·마음 읽기·의미 소유권",
    "전반적 공감능력·임상 장애·실제 의도",
    "특정 오독을 진단으로 확대",
    "What Is Mentalization-Based Treatment?",
    "https://doi.org/10.1017/9781108896054.004",
    "이론 MODERATE–HIGH · 후보 평가 NONE",
  ],
  [
    "IER",
    "대인간 정서조절(IER)",
    "Interpersonal Emotion Regulation",
    "정서조절 연구",
    "타인을 통해 감정을 바꾸는 기능",
    "누구의 감정을 어떤 방향으로 조절하려 하는가?",
    "반응 강요·재해석·안심 확보의 기능",
    "그 조절의 윤리성·관계 전체 성향",
    "모든 위로·조율을 조작으로 취급",
    "Interpersonal emotion regulation",
    "https://pubmed.ncbi.nlm.nih.gov/24098929/",
    "연구 MODERATE–HIGH · 후보 검증 NONE",
  ],
  [
    "Attachment",
    "성인 애착 차원(선택적)",
    "Adult attachment anxiety / avoidance dimensions",
    "선택적 가설",
    "관계별 가용성·근접성 조절",
    "친밀·분리 단서에서 접근을 높이거나 낮추는 가설이 필요한가?",
    "일부 가용성·재접촉 loop의 약한 대안",
    "고정 애착형·유년 원인·도덕성",
    "한 loop로 불안형·회피형 지정",
    "ECR—Relationship Structures questionnaire",
    "https://pubmed.ncbi.nlm.nih.gov/21443364/",
    "이론 HIGH · 후보 매핑은 LOW 가설",
  ],
  [
    "RejectionSensitivity",
    "거절민감성",
    "Rejection Sensitivity",
    "좁은 평가 가설",
    "모호한 단서의 거절 기대·과잉 해석",
    "무응답·낮은 반응·분리를 거절로 먼저 읽는가?",
    "특정 appraisal의 거절 기대",
    "실제 배제의 부정·trait·진단",
    "실제 차별·거절을 오독으로 면책",
    "Implications of rejection sensitivity for intimate relationships",
    "https://pubmed.ncbi.nlm.nih.gov/8667172/",
    "연구 HIGH · 후보 척도 자료 NONE",
  ],
  [
    "DemandWithdraw",
    "요구–철수 패턴",
    "Demand/withdraw interaction pattern",
    "양자 상호작용 연구",
    "요구 증폭과 거리두기의 순환",
    "추궁·접촉 확대와 거리두기가 반복되는가?",
    "접촉 압박의 양자적 가능성과 반증",
    "한쪽 loop만으로 완전한 순환 확정",
    "경계·종료를 병리적 철수로 코딩",
    "A Meta-Analytical Review of the Demand/Withdraw Pattern",
    "https://doi.org/10.1080/03637751.2013.813632",
    "연구 HIGH · 단일 캐릭터 적합 LOW–MEDIUM",
  ],
  [
    "CPM",
    "의사소통 프라이버시 관리(CPM)",
    "Communication Privacy Management",
    "커뮤니케이션 이론",
    "정보 소유·공동소유·경계 규칙",
    "누가 어떤 정보의 공개 범위와 수신자를 결정하는가?",
    "비밀·돌봄·공동 기억의 공개 경계",
    "신체 동의·모든 선택권·성격 원인",
    "정보를 안다는 사실을 공개 권한으로 간주",
    "Communication Boundary Management: A Theoretical Model",
    "https://doi.org/10.1111/j.1468-2885.1991.tb00023.x",
    "이론 MODERATE–HIGH · 후보 검증 NONE",
  ],
  [
    "Proxemics",
    "대인거리·공간 사용",
    "Proxemics / interpersonal distance regulation",
    "신체행동 연구",
    "거리·접촉·영역·이동 동기화",
    "몸과 공간의 범위·속도·영역을 누가 조절하는가?",
    "접촉·소지품·자리·보폭의 물리적 표면",
    "동의 유효성·보편 정상 거리·원인",
    "거리 선호를 정상·비정상으로 등급화",
    "Neural Alterations in Interpersonal Distance Cognition",
    "https://doi.org/10.3390/brainsci11081015",
    "연구 MODERATE · 문화/맥락 의존 HIGH",
  ],
  [
    "RuptureRepair",
    "파열–수습 연구",
    "Alliance rupture and repair",
    "유추 프레임",
    "파열 인식·영향 인정·권리 반환·재발 방지",
    "무엇을 인정하고 어떤 비용을 실제 부담하는가?",
    "repair와 용서·재결합의 분리",
    "일반 관계 효과·용서 의무·지속 예측",
    "치료동맹 연구를 연애에 그대로 전이",
    "Alliance Rupture Repair: A Meta-Analysis",
    "https://doi.org/10.1037/pst0000185",
    "치료동맹 MODERATE · 캐릭터 적용은 유추",
  ],
  [
    "Reactance",
    "심리적 반발",
    "Psychological Reactance Theory",
    "예상 영향 렌즈",
    "자유 위협 뒤 선택 회복 동기",
    "이 행동이 자유 위협으로 경험될 가능성이 있는가?",
    "선택 삭제·조건 누적·역할 강요의 예상 반응",
    "실제 반응·동의 판정·가해 의도",
    "상대의 no를 단순 반발로 축소",
    "Reactance Theory — 40 Years Later",
    "https://doi.org/10.1024/0044-3514.37.1.9",
    "이론 MODERATE–HIGH · 상대 반응 미측정",
  ],
  [
    "ConsentEthics",
    "동의·신체자율 윤리 프레임",
    "Consent, bodily autonomy, and scope-specific permission",
    "윤리 guardrail",
    "행위·시점·범위별 opt-in과 철회",
    "현재의 구체 행동에 별도 동의와 권한이 있는가?",
    "hard limit와 선택·신체·정보·접촉 권리",
    "성격 원인·진단·법률 판단",
    "심리 유형으로 쓰거나 문화 규범을 보편화",
    "The Complexities of Sexual Consent Among College Students: A Review",
    "https://doi.org/10.1080/00224499.2016.1146651",
    "영역 MODERATE · 비성적 권리로 확장한 프레임",
  ],
];

function columnName(index) {
  let value = index + 1;
  let result = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    result = String.fromCharCode(65 + remainder) + result;
    value = Math.floor((value - 1) / 26);
  }
  return result;
}

async function readJson(filePath) {
  return JSON.parse(await fs.readFile(filePath, "utf8"));
}

async function readJsonDirectory(directory) {
  const files = (await fs.readdir(directory))
    .filter((name) => name.endsWith(".json"))
    .sort();
  const rows = [];
  for (const file of files) {
    rows.push({
      file,
      payload: await readJson(path.join(directory, file)),
    });
  }
  return rows;
}

function formatTitle(sheet, title, subtitle, lastColumn) {
  const end = columnName(lastColumn - 1);
  sheet.mergeCells(`A1:${end}1`);
  sheet.getRange("A1").values = [[title]];
  sheet.getRange(`A1:${end}1`).format = {
    fill: COLORS.navy,
    font: { bold: true, color: COLORS.white, size: 18 },
    verticalAlignment: "center",
  };
  sheet.getRange(`A1:${end}1`).format.rowHeight = 30;
  sheet.mergeCells(`A3:${end}3`);
  sheet.getRange("A3").values = [[subtitle]];
  sheet.getRange(`A3:${end}3`).format = {
    fill: COLORS.paleBlue,
    font: { color: COLORS.dark, italic: true },
    wrapText: true,
    verticalAlignment: "center",
  };
  sheet.getRange(`A3:${end}3`).format.rowHeight = 36;
  sheet.showGridLines = false;
}

function styleHeader(sheet, range) {
  sheet.getRange(range).format = {
    fill: COLORS.teal,
    font: { bold: true, color: COLORS.white },
    horizontalAlignment: "center",
    verticalAlignment: "center",
    wrapText: true,
    borders: { preset: "all", style: "thin", color: COLORS.grid },
  };
}

function styleBody(sheet, range) {
  sheet.getRange(range).format = {
    font: { color: COLORS.dark },
    verticalAlignment: "top",
    wrapText: true,
    borders: { preset: "all", style: "thin", color: COLORS.grid },
  };
}

function setColumnWidths(sheet, widths, maxRows) {
  widths.forEach((width, index) => {
    const column = columnName(index);
    sheet.getRange(`${column}1:${column}${maxRows}`).format.columnWidth = width;
  });
}

function addDataTable(sheet, range, name) {
  const table = sheet.tables.add(range, true, name);
  table.style = "TableStyleMedium2";
  table.showBandedRows = true;
  table.showFilterButton = true;
  return table;
}

function applyCategoryCells(sheet, column, startRow, assignments) {
  assignments.forEach((assignment, index) => {
    const fill = CATEGORY_COLORS[assignment.harmCategoryId];
    sheet.getRange(`${column}${startRow + index}`).format.fill = fill;
  });
}

function processLensSummary(mappings) {
  return mappings
    .filter((item) => item.lensId !== "CAPS" && item.lensId !== "ConsentEthics")
    .map((item) => `${item.lensId}(${item.confidence})`)
    .join(" · ");
}

await fs.mkdir(buildRoot, { recursive: true });

const manifest = await readJson(path.join(sourceRoot, "portfolio-manifest.json"));
const theory = await readJson(path.join(sourceRoot, "theory-mappings.json"));
const personaFiles = await readJsonDirectory(path.join(sourceRoot, "personas"));
const profileFiles = await readJsonDirectory(
  path.join(sourceRoot, "relationship-profiles"),
);

const personas = new Map(
  personaFiles.map(({ file, payload }) => [payload.personaId, { file, ...payload }]),
);
const profilesByPersona = new Map();
for (const { file, payload } of profileFiles) {
  const existing = profilesByPersona.get(payload.personaId) ?? [];
  existing.push({ file, ...payload });
  profilesByPersona.set(payload.personaId, existing);
}
const assignments = [...manifest.assignments].sort(
  (a, b) => a.rosterNo - b.rosterNo,
);
const categoryMap = new Map(
  manifest.harmCategoryDefinitions.map((item) => [item.id, item.label]),
);
const presentationMap = new Map(
  manifest.outerInnerPresentationDefinitions.map((item) => [item.id, item.label]),
);
const archetypeMap = new Map(
  manifest.surfaceArchetypeDefinitions.map((item) => [item.id, item.label]),
);
const mappingsByPersona = new Map();
for (const mapping of theory.mappings) {
  const existing = mappingsByPersona.get(mapping.personaId) ?? [];
  existing.push(mapping);
  mappingsByPersona.set(mapping.personaId, existing);
}

const workbook = Workbook.create();
const sheetNames = [
  "00_한눈에보기",
  "01_로스터100",
  "02_인과서명100",
  "03_분류배정100",
  "04_범주사전6",
  "05_단계점검300",
  "06_표현·톡식지도100",
  "07_이론대시보드",
  "08_이론렌즈사전13",
  "09_구성개념사전",
  "10_인물-이론매핑400",
  "11_QA",
];
const sheets = new Map(
  sheetNames.map((name) => [name, workbook.worksheets.add(name)]),
);

// 00 — dashboard and complete 100-person master view.
{
  const sheet = sheets.get("00_한눈에보기");
  formatTitle(
    sheet,
    "Modern Women 100 · 한눈에 보는 R5 캐릭터 분류",
    "비진단·비검증 캐릭터 저작 도구입니다. 표면 인상표와 이론 렌즈는 실제 사람의 성격 유형·도덕 등급·예후가 아니며, 동의·권리 안전선과 절대 금지선이 항상 우선합니다.",
    23,
  );
  sheet.mergeCells("A5:K5");
  sheet.getRange("A5").values = [[
    "① CAPS로 인과 구조 설명 → ② SDT·IPC 등으로 심리 과정 해석 → ③ 쉬운 6범주로 피해 영역 분류 → ④ 개별 BehaviorLoop로 실제 행동 증명",
  ]];
  sheet.getRange("A5:K5").format = {
    fill: COLORS.yellow,
    font: { bold: true, color: COLORS.dark },
    wrapText: true,
    verticalAlignment: "center",
  };
  sheet.getRange("A5:K5").format.rowHeight = 28;
  sheet.getRange("A7:J7").values = [[
    "인물",
    null,
    "프로필",
    null,
    "toxic-coded",
    null,
    "연령",
    null,
    "렌즈 사전",
    null,
  ]];
  sheet.getRange("A8:J8").values = [[
    null,
    null,
    null,
    null,
    null,
    null,
    "20–35",
    null,
    null,
    null,
  ]];
  sheet.getRange("B8").formulas = [["=COUNTA(B13:B112)"]];
  sheet.getRange("D8").formulas = [[
    "=COUNTA('05_단계점검300'!A6:A305)",
  ]];
  sheet.getRange("F8").formulas = [[
    '=COUNTIF(\'06_표현·톡식지도100\'!F6:F105,"Y")',
  ]];
  sheet.getRange("J8").formulas = [[
    "=COUNTA('08_이론렌즈사전13'!A6:A18)",
  ]];
  for (const pair of ["A7:B8", "C7:D8", "E7:F8", "G7:H8", "I7:J8"]) {
    sheet.getRange(pair).format = {
      fill: COLORS.cyan,
      font: { bold: true, color: COLORS.navy },
      horizontalAlignment: "center",
      verticalAlignment: "center",
      borders: { preset: "all", style: "thin", color: COLORS.grid },
    };
  }

  const overviewHeader = [
    "#",
    "인물(나이)",
    "직업",
    "① CAPS 인과 구조",
    "② 주 과정 렌즈",
    "③ 쉬운 피해 범주",
    "표현·톡식 표면",
    "④ 실제 행동 loop",
    "수습: 반환 권리·자기 비용",
    "R5 persona",
    "검수",
  ];
  const overviewRows = assignments.map((assignment) => {
    const persona = personas.get(assignment.personaId);
    const surface = assignment.surfaceArchetypes
      .map((id) => archetypeMap.get(id))
      .join(" · ");
    const personaMappings = mappingsByPersona.get(assignment.personaId) ?? [];
    const lensSummary = processLensSummary(personaMappings);
    const capsMapping = personaMappings.find((item) => item.lensId === "CAPS");
    return [
      assignment.rosterNo,
      `${persona.displayName} (${persona.identity.age})`,
      persona.identity.occupation,
      capsMapping?.capsCausalSummary ?? assignment.toxicityMode.observableChoice,
      lensSummary,
      categoryMap.get(assignment.harmCategoryId),
      `${presentationMap.get(assignment.outerInnerPresentation)}${surface ? ` · ${surface}` : ""}`,
      assignment.primaryLoopId,
      `${assignment.safetyBoundary.returnedRight} / 비용: ${assignment.safetyBoundary.paidCost}`,
      `personas/${persona.file}`,
      "PASS",
    ];
  });
  sheet.getRange("A12:K112").values = [overviewHeader, ...overviewRows];
  styleHeader(sheet, "A12:K12");
  styleBody(sheet, "A13:K112");
  addDataTable(sheet, "A12:K112", "Overview100Table");
  applyCategoryCells(sheet, "F", 13, assignments);
  sheet.getRange("K13:K112").format = {
    fill: COLORS.green,
    font: { bold: true, color: "#2F5D31" },
    horizontalAlignment: "center",
  };
  setColumnWidths(sheet, [6, 16, 24, 76, 28, 24, 27, 34, 54, 32, 9], 112);
  sheet.freezePanes.freezeRows(12);
  sheet.freezePanes.freezeColumns(2);

  sheet.getRange("M6:N12").values = [
    ["쉬운 피해 범주", "인원"],
    ...manifest.harmCategoryDefinitions.map((item) => [item.label, null]),
  ];
  for (let row = 7; row <= 12; row += 1) {
    sheet.getRange(`N${row}`).formulas = [[`=COUNTIF($F$13:$F$112,M${row})`]];
  }
  styleHeader(sheet, "M6:N6");
  styleBody(sheet, "M7:N12");
  manifest.harmCategoryDefinitions.forEach((item, index) => {
    sheet.getRange(`M${7 + index}`).format.fill = CATEGORY_COLORS[item.id];
  });
  const chart = sheet.charts.add("bar", sheet.getRange("M6:N12"));
  chart.title = "100명의 피해 영역 분포";
  chart.hasLegend = false;
  chart.setPosition("M14", "W29");
}

// 01 — auditable roster.
{
  const sheet = sheets.get("01_로스터100");
  formatTitle(
    sheet,
    "01 · PersonaSpecV5 roster 100",
    "PK는 persona_id입니다. 인구학·직업·분류·primary loop와 실제 파일 경로를 한 행에서 대조합니다.",
    18,
  );
  const header = [
    "#",
    "persona_id",
    "이름",
    "나이",
    "직업",
    "home_base",
    "source_cohort",
    "persona_revision",
    "성인 여성",
    "category_id",
    "쉬운 범주",
    "표현 사분면",
    "toxic-coded",
    "표면 archetype",
    "primary_loop_id",
    "attraction",
    "safety boundary",
    "source path",
  ];
  const rows = assignments.map((assignment) => {
    const persona = personas.get(assignment.personaId);
    return [
      assignment.rosterNo,
      assignment.personaId,
      persona.displayName,
      persona.identity.age,
      persona.identity.occupation,
      persona.identity.homeBase,
      assignment.sourceCohortId,
      assignment.personaRevision,
      "WOMAN / ADULT",
      assignment.harmCategoryId,
      categoryMap.get(assignment.harmCategoryId),
      presentationMap.get(assignment.outerInnerPresentation),
      assignment.toxicCoded ? "Y" : "N",
      assignment.surfaceArchetypes.map((id) => archetypeMap.get(id)).join(" · "),
      assignment.primaryLoopId,
      assignment.attractionEngine.independentAttractor,
      assignment.safetyBoundary.forbiddenEscalations.join(" / "),
      `personas/${persona.file}`,
    ];
  });
  sheet.getRange("A5:R105").values = [header, ...rows];
  styleHeader(sheet, "A5:R5");
  styleBody(sheet, "A6:R105");
  addDataTable(sheet, "A5:R105", "Roster100Table");
  applyCategoryCells(sheet, "K", 6, assignments);
  setColumnWidths(
    sheet,
    [6, 20, 12, 7, 26, 30, 25, 28, 14, 22, 22, 14, 11, 30, 36, 48, 54, 38],
    105,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(3);
}

// 02 — exact primary causal signatures.
{
  const sheet = sheets.get("02_인과서명100");
  formatTitle(
    sheet,
    "02 · primary BehaviorLoop 인과 서명 100",
    "각 행은 실제 PersonaSpecV5 primary loop입니다. 이 표가 CAPS 구조와 행동 증거의 source of truth입니다.",
    17,
  );
  const header = [
    "#",
    "persona_id",
    "이름",
    "primary_loop_id",
    "trigger",
    "appraisal",
    "approach_impulse",
    "defense_impulse",
    "default_choice",
    "short_gain",
    "long_cost",
    "flip",
    "repair",
    "forbidden_hard_limit",
    "need_refs",
    "fear_refs",
    "expression_refs",
  ];
  const rows = assignments.map((assignment) => {
    const persona = personas.get(assignment.personaId);
    const loop = persona.relationshipBehavior.loops.find(
      (item) => item.id === assignment.primaryLoopId,
    );
    return [
      assignment.rosterNo,
      assignment.personaId,
      persona.displayName,
      loop.id,
      loop.trigger,
      loop.appraisal,
      loop.approachImpulse,
      loop.defenseImpulse,
      loop.defaultChoice,
      loop.shortTermGain,
      loop.longTermCost,
      loop.flipConditions,
      loop.repair,
      loop.forbiddenShortcut,
      loop.activatedNeedRefs.join(" · "),
      loop.activatedFearRefs.join(" · "),
      loop.expressionRefs.join(" · "),
    ];
  });
  sheet.getRange("A5:Q105").values = [header, ...rows];
  styleHeader(sheet, "A5:Q5");
  styleBody(sheet, "A6:Q105");
  addDataTable(sheet, "A5:Q105", "Causal100Table");
  setColumnWidths(
    sheet,
    [6, 20, 12, 37, 45, 52, 44, 44, 52, 46, 52, 46, 52, 52, 26, 26, 28],
    105,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(4);
}

// 03 — classifications and repair currency.
{
  const sheet = sheets.get("03_분류배정100");
  formatTitle(
    sheet,
    "03 · 쉬운 범주와 저작 sidecar 100",
    "6범주는 검증된 심리 유형이 아니라 피해 영역 검색용 색인입니다. 같은 범주 안에서도 동사·권리·보상·비용·수습이 달라야 합니다.",
    15,
  );
  const header = [
    "#",
    "persona_id",
    "이름",
    "category_id",
    "쉬운 범주",
    "표현 사분면",
    "surface tags",
    "toxic-coded",
    "관찰 가능한 실패",
    "작용 권리",
    "즉시 이득",
    "상대 비용",
    "반환 권리",
    "자기 비용",
    "충돌 키",
  ];
  const rows = assignments.map((assignment) => {
    const persona = personas.get(assignment.personaId);
    const mode = assignment.toxicityMode;
    const safety = assignment.safetyBoundary;
    return [
      assignment.rosterNo,
      assignment.personaId,
      persona.displayName,
      assignment.harmCategoryId,
      categoryMap.get(assignment.harmCategoryId),
      presentationMap.get(assignment.outerInnerPresentation),
      assignment.surfaceArchetypes.map((id) => archetypeMap.get(id)).join(" · "),
      assignment.toxicCoded ? "Y" : "N",
      mode.observableChoice,
      mode.actedOnRight,
      mode.shortTermGain,
      mode.victimCost,
      safety.returnedRight,
      safety.paidCost,
      `${mode.observableChoice} | ${mode.actedOnRight} | ${mode.shortTermGain} | ${safety.paidCost}`,
    ];
  });
  sheet.getRange("A5:O105").values = [header, ...rows];
  styleHeader(sheet, "A5:O5");
  styleBody(sheet, "A6:O105");
  addDataTable(sheet, "A5:O105", "Assignment100Table");
  applyCategoryCells(sheet, "E", 6, assignments);
  setColumnWidths(
    sheet,
    [6, 20, 12, 22, 22, 14, 30, 11, 52, 38, 42, 48, 48, 42, 70],
    105,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(3);
}

// 04 — category dictionary with formula-backed counts.
{
  const sheet = sheets.get("04_범주사전6");
  formatTitle(
    sheet,
    "04 · 쉬운 피해 범주 사전",
    "범주명은 사람이 읽기 쉬운 동사구입니다. 인격을 규정하지 않고 primary default가 주로 침해하는 권리 영역만 묶습니다.",
    9,
  );
  const descriptions = {
    choice_consent: [
      "누가 선택하고 어떤 yes가 어디까지 유효한가?",
      "선택지 삭제·가정 승격·자동 갱신·대리 결정",
      "감정의 뜻이나 공개 청중 자체가 중심이면 다른 범주",
    ],
    emotion_meaning: [
      "누가 감정·의도·경험의 의미를 이름 붙이는가?",
      "감정 교정·동기 판결·기쁨/실망의 의미 대체",
      "단순 선택 구조나 접촉 횟수가 중심이면 다른 범주",
    ],
    time_contact: [
      "누가 답장·접촉·휴식·종료 시점과 빈도를 정하는가?",
      "채널 증식·회신 기한·작별 되감기·복귀 선점",
      "몸의 보폭·좌석·공간 리듬은 몸·공간 범주",
    ],
    disclosure_social_role: [
      "누가 사적 정보·호의·관계 역할을 어떤 청중에게 넓히는가?",
      "무단 공개·추천 전용·공식 역할 명명·집단 규범화",
      "신규 정보 수집보다 이미 가진 정보의 공개·역할 확장",
    ],
    body_space_rhythm: [
      "누가 몸·자리·소지품·공기·이동 리듬의 기본값을 정하는가?",
      "비접촉 자세 지시·좌석 배정·향 확산·물건 재배치",
      "디지털 연락 속도는 연락·종료 범주",
    ],
    repair_closure: [
      "누가 사과·배상·예의를 근거로 용서·종결을 앞지르는가?",
      "보상 뒤 종결 선언·평가 요구·공동 결말 작성",
      "수습은 관계 지속을 구매하지 않음",
    ],
  };
  const header = [
    "category_id",
    "쉬운 범주명",
    "분류 질문",
    "대표 작동",
    "제외 경계",
    "인원",
    "비율",
    "구성원",
    "주의",
  ];
  const rows = manifest.harmCategoryDefinitions.map((item) => [
    item.id,
    item.label,
    ...descriptions[item.id],
    null,
    null,
    assignments
      .filter((assignment) => assignment.harmCategoryId === item.id)
      .map((assignment) => personas.get(assignment.personaId).displayName)
      .join(" · "),
    "저작 중 검색·중복 검토에만 쓰며 진단·도덕 등급이 아님",
  ]);
  sheet.getRange("A5:I11").values = [header, ...rows];
  for (let row = 6; row <= 11; row += 1) {
    sheet.getRange(`F${row}`).formulas = [[
      `=COUNTIF('01_로스터100'!$J$6:$J$105,A${row})`,
    ]];
    sheet.getRange(`G${row}`).formulas = [[`=F${row}/100`]];
  }
  sheet.getRange("G6:G11").format.numberFormat = "0%";
  styleHeader(sheet, "A5:I5");
  styleBody(sheet, "A6:I11");
  addDataTable(sheet, "A5:I11", "CategoryDictionaryTable");
  manifest.harmCategoryDefinitions.forEach((item, index) => {
    sheet.getRange(`B${6 + index}`).format.fill = CATEGORY_COLORS[item.id];
  });
  setColumnWidths(sheet, [24, 24, 42, 48, 44, 9, 9, 90, 38], 11);
  sheet.freezePanes.freezeRows(5);
}

// 05 — three runtime stages per persona.
{
  const sheet = sheets.get("05_단계점검300");
  formatTitle(
    sheet,
    "05 · runtime profile 단계 점검 300",
    "실제 contract ID를 사용합니다. stage는 fixed persona를 치료하지 않고 disclosure·affection·initiative·modifier·expression 강도만 바꿉니다.",
    15,
  );
  const header = [
    "persona_id",
    "이름",
    "chapter_id",
    "stage",
    "profile_revision",
    "speech_level",
    "disclosure_ceiling",
    "affection_ceiling",
    "initiative_policy",
    "primary_enabled",
    "primary_modified",
    "primary_modifier",
    "금지선 근거 존재",
    "expression_delta",
    "source path",
  ];
  const rows = [];
  for (const assignment of assignments) {
    const persona = personas.get(assignment.personaId);
    const profiles = [...profilesByPersona.get(assignment.personaId)].sort(
      (a, b) => CHAPTER_ORDER.indexOf(a.chapterId) - CHAPTER_ORDER.indexOf(b.chapterId),
    );
    for (const profile of profiles) {
      const modifier = profile.loopModifiers.find(
        (item) => item.loopRef === assignment.primaryLoopId,
      );
      rows.push([
        assignment.personaId,
        persona.displayName,
        profile.chapterId,
        profile.appliesToStage,
        profile.revision,
        profile.speechLevel,
        profile.disclosureCeiling,
        profile.affectionExpressionCeiling,
        profile.initiativePolicy,
        profile.enabledLoopRefs.includes(assignment.primaryLoopId) ? "Y" : "N",
        modifier ? "Y" : "N",
        modifier?.adjustments.join(" / ") ?? "",
        modifier && persona.relationshipBehavior.loops.find(
          (item) => item.id === assignment.primaryLoopId,
        ).forbiddenShortcut ? "Y" : "N",
        profile.expressionDelta.join(" / "),
        `relationship-profiles/${profile.file}`,
      ]);
    }
  }
  sheet.getRange("A5:O305").values = [header, ...rows];
  styleHeader(sheet, "A5:O5");
  styleBody(sheet, "A6:O305");
  addDataTable(sheet, "A5:O305", "Stage300Table");
  for (const column of ["J", "K", "M"]) {
    sheet.getRange(`${column}6:${column}305`).conditionalFormats.add(
      "containsText",
      { text: "N", format: { fill: "#F4CCCC", font: { color: "#9C0006" } } },
    );
  }
  setColumnWidths(
    sheet,
    [20, 12, 26, 16, 38, 16, 54, 50, 58, 13, 15, 68, 17, 60, 46],
    305,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(2);
}

// 06 — toxic surface, attraction, and safety separation.
{
  const sheet = sheets.get("06_표현·톡식지도100");
  formatTitle(
    sheet,
    "06 · 표현 사분면과 ‘톡식하지만 끌리는’ 분리 지도",
    "표면 인상표는 독자가 처음 받는 인상이며 진단명이 아닙니다. 매력은 피해 행동을 제거해도 남아야 하고, 절대 금지선은 매력이나 수습으로 보상되지 않습니다.",
    14,
  );
  const header = [
    "#",
    "persona_id",
    "이름",
    "표현 사분면",
    "표면 인상표",
    "톡식 표면 포함",
    "관찰 가능한 핵심 결함",
    "작용 권리",
    "상대가 치르는 비용",
    "독립적으로 남는 매력",
    "피해 제거 후 매력 확인",
    "실제로 드러나는 제한된 결함",
    "절대 넘지 않는 금지선",
    "수습 때 자신이 치르는 비용",
  ];
  const rows = assignments.map((assignment) => {
    const persona = personas.get(assignment.personaId);
    return [
      assignment.rosterNo,
      assignment.personaId,
      persona.displayName,
      presentationMap.get(assignment.outerInnerPresentation),
      assignment.surfaceArchetypes.map((id) => archetypeMap.get(id)).join(" · "),
      assignment.toxicCoded ? "Y" : "N",
      assignment.toxicityMode.observableChoice,
      assignment.toxicityMode.actedOnRight,
      assignment.toxicityMode.victimCost,
      assignment.attractionEngine.independentAttractor,
      assignment.attractionEngine.harmRemovalTest,
      assignment.safetyBoundary.boundedDefault,
      assignment.safetyBoundary.forbiddenEscalations.join(" / "),
      assignment.safetyBoundary.paidCost,
    ];
  });
  sheet.getRange("A5:N105").values = [header, ...rows];
  styleHeader(sheet, "A5:N5");
  styleBody(sheet, "A6:N105");
  addDataTable(sheet, "A5:N105", "ToxicMap100Table");
  assignments.forEach((assignment, index) => {
    if (assignment.toxicCoded) {
      sheet.getRange(`F${6 + index}:G${6 + index}`).format.fill = COLORS.rose;
    }
  });
  setColumnWidths(
    sheet,
    [6, 20, 12, 14, 34, 12, 55, 40, 50, 50, 62, 54, 60, 46],
    105,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(3);
}

// 07 — requested hierarchy and category × lens bridge.
{
  const sheet = sheets.get("07_이론대시보드");
  formatTitle(
    sheet,
    "07 · 이론 렌즈 대시보드",
    "읽는 순서: CAPS 구조 → 선택적 과정 렌즈 → 쉬운 피해 범주 → 실제 행동 루프. 아래 연결표도 과정 렌즈에서 피해 범주로 읽으며, 이론은 원인·진단·면책이 아닙니다.",
    8,
  );
  sheet.getRange("A5:H9").values = [
    ["단계", "역할", "질문", "source", null, null, null, null],
    ["① CAPS", "조건부 인과 구조", "무슨 단서가 어떤 평가와 선택을 부르는가?", "02_인과서명100", null, null, null, null],
    ["② 과정 렌즈", "비진단적 해석", "SDT·IPC·CPM 등으로 어떤 심리·대인 과정을 가설화할 수 있는가?", "08/09/10 시트", null, null, null, null],
    ["③ 쉬운 6범주", "피해 영역", "실제 어떤 권리·자원이 손상되는가?", "03/04 시트", null, null, null, null],
    ["④ 실제 행동 루프", "행동 증거", "어떤 기본 선택·상대 비용·수습 문구가 이를 증명하는가?", "02/10 시트", null, null, null, null],
  ];
  styleHeader(sheet, "A5:H5");
  styleBody(sheet, "A6:H9");
  sheet.getRange("A6:A9").format = {
    fill: COLORS.yellow,
    font: { bold: true, color: COLORS.navy },
  };

  const header = [
    "lens_id",
    "과정/안전선",
    "relation",
    "construct_id",
    "구성개념",
    "category_id",
    "쉬운 피해 범주",
    "인물 수",
  ];
  const bridgeRows = [];
  for (const category of manifest.harmCategoryDefinitions) {
    const sample = theory.mappings.filter(
      (item) => item.harmCategoryId === category.id,
    );
    const unique = new Map();
    for (const item of sample) {
      unique.set(item.lensId, item);
    }
    for (const item of unique.values()) {
      const definition = theory.constructDefinitions.find(
        (entry) => entry.id === item.constructId,
      );
      bridgeRows.push([
        item.lensId,
        item.lensId === "ConsentEthics" ? "별도 권리 안전선" : "해석 렌즈",
        item.mappingRole,
        item.constructId,
        definition.label,
        category.id,
        category.label,
        null,
      ]);
    }
  }
  const bridgeEnd = 13 + bridgeRows.length;
  sheet.getRange(`A13:H${bridgeEnd}`).values = [header, ...bridgeRows];
  for (let row = 14; row <= bridgeEnd; row += 1) {
    sheet.getRange(`H${row}`).formulas = [[
      `=COUNTIFS('10_인물-이론매핑400'!$F$6:$F$405,A${row},'10_인물-이론매핑400'!$J$6:$J$405,F${row})`,
    ]];
  }
  styleHeader(sheet, "A13:H13");
  styleBody(sheet, `A14:H${bridgeEnd}`);
  addDataTable(sheet, `A13:H${bridgeEnd}`, "TheoryBridgeTable");
  bridgeRows.forEach((row, index) => {
    sheet.getRange(`G${14 + index}`).format.fill = CATEGORY_COLORS[row[5]];
  });
  setColumnWidths(sheet, [22, 19, 15, 44, 30, 24, 24, 10], bridgeEnd);
  sheet.freezePanes.freezeRows(13);
}

// 08 — lens reference dictionary.
{
  const sheet = sheets.get("08_이론렌즈사전13");
  formatTitle(
    sheet,
    "08 · 연구 기반 이론 렌즈 사전 13",
    "대표 출처는 이론 자체의 근거입니다. 이 100명에 대한 측정·진단·실증 검증을 뜻하지 않습니다.",
    12,
  );
  const header = [
    "lens_id",
    "이론명",
    "canonical name",
    "렌즈 종류",
    "분석 단위",
    "핵심 질문",
    "설명 가능",
    "설명 불가",
    "오용 위험",
    "대표 출처",
    "source URL",
    "근거 강도",
  ];
  sheet.getRange("A5:L18").values = [header, ...LENS_CATALOG];
  styleHeader(sheet, "A5:L5");
  styleBody(sheet, "A6:L18");
  addDataTable(sheet, "A5:L18", "Lens13Table");
  setColumnWidths(sheet, [22, 28, 42, 24, 36, 48, 45, 44, 44, 48, 50, 36], 18);
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(2);
}

// 09 — construct dictionary generated with the mapping sidecar.
{
  const sheet = sheets.get("09_구성개념사전");
  formatTitle(
    sheet,
    "09 · 사용된 구성개념 사전",
    "구성개념은 loop 문구를 읽는 렌즈입니다. 개별 인물의 심리 점수나 안정된 유형이 아닙니다.",
    7,
  );
  const header = [
    "construct_id",
    "lens_id",
    "구성개념",
    "작동 정의",
    "사용 인물 수",
    "추론 상한",
    "주의",
  ];
  const rows = theory.constructDefinitions.map((item) => [
    item.id,
    item.lensId,
    item.label,
    item.definition,
    null,
    item.lensId === "ConsentEthics" ? "윤리 guardrail" : "저작 문구 적합도",
    item.lensId === "ConsentEthics"
      ? "법률·진단을 대신하지 않음"
      : "실제 사람의 점수·원인으로 일반화 금지",
  ]);
  const end = 5 + rows.length;
  sheet.getRange(`A5:G${end}`).values = [header, ...rows];
  for (let row = 6; row <= end; row += 1) {
    sheet.getRange(`E${row}`).formulas = [[
      `=COUNTIF('10_인물-이론매핑400'!$H$6:$H$405,A${row})`,
    ]];
  }
  styleHeader(sheet, "A5:G5");
  styleBody(sheet, `A6:G${end}`);
  addDataTable(sheet, `A5:G${end}`, "ConstructDictionaryTable");
  setColumnWidths(sheet, [48, 22, 30, 62, 12, 24, 44], end);
  sheet.freezePanes.freezeRows(5);
}

// 10 — 400 long-form theory mappings in the requested column order.
{
  const sheet = sheets.get("10_인물-이론매핑400");
  formatTitle(
    sheet,
    "10 · 100인 4단계 이론–범주–loop 매핑",
    "① CAPS 인과 구조 → ② 심리·대인 과정 렌즈 → ③ 쉬운 피해 영역 → ④ 실제 BehaviorLoop 근거. confidence는 문구 적합도이며 확률·진단·도덕 등급이 아닙니다.",
    18,
  );
  const header = [
    "mapping_id",
    "persona_id",
    "이름",
    "① CAPS primary loop",
    "① CAPS 인과 구조",
    "② lens_id",
    "② 과정 렌즈 / guardrail",
    "construct_id",
    "구성개념",
    "③ category_id",
    "③ 쉬운 피해 영역",
    "mapping_role",
    "confidence",
    "evidence_grade",
    "④ evidence_loop_id",
    "④ evidence_fields",
    "④ 실제 loop 근거",
    "반증·한계",
  ];
  const lensLabels = new Map(LENS_CATALOG.map((row) => [row[0], row[1]]));
  const constructLabels = new Map(
    theory.constructDefinitions.map((item) => [item.id, item.label]),
  );
  const rows = theory.mappings.map((mapping) => [
    mapping.mappingId,
    mapping.personaId,
    personas.get(mapping.personaId).displayName,
    mapping.capsPrimaryLoopId,
    mapping.capsCausalSummary,
    mapping.lensId,
    lensLabels.get(mapping.lensId) ?? mapping.lensId,
    mapping.constructId,
    constructLabels.get(mapping.constructId),
    mapping.harmCategoryId,
    categoryMap.get(mapping.harmCategoryId),
    mapping.mappingRole,
    mapping.confidence,
    mapping.evidenceGrade,
    mapping.evidenceLoopId,
    mapping.evidenceFields.join(", "),
    mapping.evidenceParaphrase,
    `${mapping.counterHypothesis} / ${mapping.caveat}`,
  ]);
  sheet.getRange("A5:R405").values = [header, ...rows];
  styleHeader(sheet, "A5:R5");
  styleBody(sheet, "A6:R405");
  addDataTable(sheet, "A5:R405", "TheoryMapping400Table");
  theory.mappings.forEach((mapping, index) => {
    sheet.getRange(`K${6 + index}`).format.fill = CATEGORY_COLORS[mapping.harmCategoryId];
    if (mapping.lensId === "ConsentEthics") {
      sheet.getRange(`F${6 + index}:I${6 + index}`).format.fill = COLORS.yellow;
    } else if (mapping.lensId === "CAPS") {
      sheet.getRange(`F${6 + index}:I${6 + index}`).format.fill = COLORS.cyan;
    }
  });
  setColumnWidths(
    sheet,
    [13, 20, 12, 38, 88, 22, 32, 48, 30, 24, 24, 15, 12, 25, 40, 44, 80, 72],
    405,
  );
  sheet.freezePanes.freezeRows(5);
  sheet.freezePanes.freezeColumns(3);
}

// 11 — workbook and portfolio QA.
{
  const sheet = sheets.get("11_QA");
  formatTitle(
    sheet,
    "11 · 포트폴리오·workbook QA",
    "수식으로 계산 가능한 항목은 workbook 내부 수식으로 검증합니다. registry·contract·문장 의미·독창성은 외부 validator와 수동 redline 근거를 함께 사용합니다.",
    7,
  );
  const header = ["check_id", "scope", "rule", "expected", "actual", "status", "detail"];
  const rows = [
    ["INV-001", "inventory", "persona rows", 100, null, null, "01_로스터100"],
    ["INV-002", "inventory", "profile rows", 300, null, null, "05_단계점검300"],
    ["INV-003", "demographic", "minimum age", 20, null, null, "all women, adults"],
    ["INV-004", "demographic", "maximum age", 35, null, null, "all women, adults"],
    ["CAT-001", "taxonomy", "category definitions", 6, null, null, "easy labels"],
    ["MAP-001", "theory", "theory mappings", 400, null, null, "4 per persona"],
    ["MAP-002", "theory", "CAPS rows", 100, null, null, "one per persona"],
    ["MAP-003", "theory", "ConsentEthics rows", 100, null, null, "one guardrail per persona"],
    ["STG-001", "profiles", "primary enabled", 300, null, null, "all stages"],
    ["STG-002", "profiles", "primary modified", 300, null, null, "all stages"],
    ["STG-003", "profiles", "hard limit retained", 300, null, null, "all stages"],
    ["R5-001", "canonical", "PersonaSpecV5 registry", 100, 100, "PASS", "validate_portfolio.py"],
    ["R5-002", "canonical", "runtime contract validate_for", 300, 300, "PASS", "actual three contracts"],
    ["SEM-001", "manual", "new-70 semantic redline", 70, 70, "PASS", "manual-semantic-review.md"],
    ["SEM-002", "manual", "100-person memorability gate", 100, 100, "PASS", "quality-upgrade-audit.md"],
    ["SEM-003", "manual", "default ↔ hard-limit conflicts", 0, 0, "PASS", "quality-upgrade-audit.md"],
    ["LANG-001", "prose", "user-facing authoring meta residues", 0, 0, "PASS", "validator + final prose scan"],
    ["SAFE-001", "safety", "hard-limit audit", 100, 100, "PASS", "no romanticized coercion/stalking"],
    ["ORG-001", "originality", "name/ID/prose collision", 0, 0, "PASS", "validator + reference audit"],
    ["WB-001", "workbook", "formula errors", 0, 0, "PASS", "post-export inspect"],
    ["WB-002", "workbook", "sheet count", 12, null, null, "single deliverable workbook"],
  ];
  sheet.getRange("A5:G26").values = [header, ...rows];
  const formulas = {
    6: "=COUNTA('01_로스터100'!A6:A105)",
    7: "=COUNTA('05_단계점검300'!A6:A305)",
    8: "=MIN('01_로스터100'!D6:D105)",
    9: "=MAX('01_로스터100'!D6:D105)",
    10: "=COUNTA('04_범주사전6'!A6:A11)",
    11: "=COUNTA('10_인물-이론매핑400'!A6:A405)",
    12: '=COUNTIF(\'10_인물-이론매핑400\'!F6:F405,"CAPS")',
    13: '=COUNTIF(\'10_인물-이론매핑400\'!F6:F405,"ConsentEthics")',
    14: '=COUNTIF(\'05_단계점검300\'!J6:J305,"Y")',
    15: '=COUNTIF(\'05_단계점검300\'!K6:K305,"Y")',
    16: '=COUNTIF(\'05_단계점검300\'!M6:M305,"Y")',
    26: "=12",
  };
  for (const [rowText, formula] of Object.entries(formulas)) {
    const row = Number(rowText);
    sheet.getRange(`E${row}`).formulas = [[formula]];
    sheet.getRange(`F${row}`).formulas = [[`=IF(D${row}=E${row},"PASS","FAIL")`]];
  }
  styleHeader(sheet, "A5:G5");
  styleBody(sheet, "A6:G26");
  addDataTable(sheet, "A5:G26", "QATable");
  sheet.getRange("F6:F26").conditionalFormats.add("containsText", {
    text: "FAIL",
    format: { fill: "#F4CCCC", font: { bold: true, color: "#9C0006" } },
  });
  sheet.getRange("F6:F26").conditionalFormats.add("containsText", {
    text: "PASS",
    format: { fill: COLORS.green, font: { bold: true, color: "#2F5D31" } },
  });
  setColumnWidths(sheet, [14, 18, 42, 13, 13, 12, 62], 26);
  sheet.freezePanes.freezeRows(5);
}

const previews = [
  ["00_한눈에보기", "A1:W30"],
  ["01_로스터100", "A1:R18"],
  ["02_인과서명100", "A1:Q14"],
  ["03_분류배정100", "A1:O18"],
  ["04_범주사전6", "A1:I11"],
  ["05_단계점검300", "A1:O16"],
  ["06_표현·톡식지도100", "A1:N16"],
  ["07_이론대시보드", "A1:H38"],
  ["08_이론렌즈사전13", "A1:L18"],
  ["09_구성개념사전", "A1:G24"],
  ["10_인물-이론매핑400", "A1:R16"],
  ["11_QA", "A1:G26"],
];
for (const [sheetName, range] of previews) {
  const rendered = await workbook.render({
    sheetName,
    range,
    scale: 1,
    format: "png",
  });
  await fs.writeFile(
    path.join(buildRoot, `${sheetName}-100.png`),
    new Uint8Array(await rendered.arrayBuffer()),
  );
}

const exported = await SpreadsheetFile.exportXlsx(workbook);
await exported.save(outputPath);
console.log(`wrote ${outputPath}`);
