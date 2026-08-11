import fs from "node:fs/promises";
import path from "node:path";
import { FileBlob, SpreadsheetFile } from "@oai/artifact-tool";

const repoRoot = process.cwd();
const outputRoot = path.join(repoRoot, "outputs/019fe2e4-8cbd-7a40-bef6-dcd179d03174");
const buildRoot = path.join(outputRoot, "workbook-build");
const sourcePath = path.join(outputRoot, "modern-women-100-r5-theory-classification.xlsx");
const workbook = await SpreadsheetFile.importXlsx(await FileBlob.load(sourcePath));
const names = [
  "00_한눈에보기", "01_로스터100", "02_인과서명100", "03_분류배정100",
  "04_범주사전6", "05_단계점검300", "06_표현·톡식지도100", "07_이론대시보드",
  "08_이론렌즈사전13", "09_구성개념사전", "10_인물-이론매핑400", "11_QA",
];

const summary = await workbook.inspect({ kind: "workbook,sheet", include: "id,name", maxChars: 10000 });
const errors = await workbook.inspect({
  kind: "match", searchTerm: "#REF!|#DIV/0!|#VALUE!|#NAME\\?|#N/A",
  options: { useRegex: true, maxResults: 300 }, summary: "final formula error scan",
});
const keyRanges = [
  ["00_한눈에보기", "A1:N18"], ["01_로스터100", "A1:J8"], ["03_분류배정100", "A1:H8"],
  ["04_범주사전6", "A1:J10"], ["05_단계점검300", "A1:K8"], ["08_이론렌즈사전13", "A1:L18"],
  ["10_인물-이론매핑400", "A1:R8"], ["11_QA", "A1:J12"],
];
const inspections = [];
for (const [sheetName, range] of keyRanges) {
  const result = await workbook.inspect({ kind: "table", range: `${sheetName}!${range}`, include: "values,formulas", tableMaxRows: 18, tableMaxCols: 18, maxChars: 6000 });
  inspections.push({ sheetName, range, ndjson: result.ndjson });
}

const countRows = async (sheetName, range) => (workbook.worksheets.getItem(sheetName).getRange(range).values).filter((row) => row.some((value) => value !== null && value !== "")).length;
const counts = {
  people: await countRows("01_로스터100", "A6:J105"),
  stages: await countRows("05_단계점검300", "A6:K305"),
  categories: await countRows("04_범주사전6", "A6:J11"),
  theoryMappings: await countRows("10_인물-이론매핑400", "A6:R405"),
};

await fs.writeFile(path.join(buildRoot, "r5-verification.json"), JSON.stringify({ sheets: names, counts, summary: summary.ndjson, errors: errors.ndjson, inspections }, null, 2));
const previews = [
  ["00_한눈에보기", "A1:W30"], ["01_로스터100", "A1:R18"], ["02_인과서명100", "A1:Q14"],
  ["03_분류배정100", "A1:O18"], ["04_범주사전6", "A1:I11"], ["05_단계점검300", "A1:O16"],
  ["06_표현·톡식지도100", "A1:N16"], ["07_이론대시보드", "A1:H38"], ["08_이론렌즈사전13", "A1:L18"],
  ["09_구성개념사전", "A1:G24"], ["10_인물-이론매핑400", "A1:R16"], ["11_QA", "A1:G26"],
];
for (const [sheetName, range] of previews) {
  const image = await workbook.render({ sheetName, range, scale: 1, format: "png" });
  await fs.writeFile(path.join(buildRoot, `r5-${sheetName}.png`), new Uint8Array(await image.arrayBuffer()));
}
console.log(JSON.stringify({ sheets: names.length, counts, errors: errors.ndjson }));
