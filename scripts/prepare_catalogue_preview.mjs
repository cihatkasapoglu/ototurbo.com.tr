import fs from "node:fs";

const live = JSON.parse(fs.readFileSync("data/products.json", "utf8"));
const source = JSON.parse(fs.readFileSync("data/sifirturbo-import.json", "utf8"));

const slugify = value => String(value || "").toLocaleLowerCase("tr-TR")
  .normalize("NFD").replace(/[\\u0300-\\u036f]/g, "")
  .replace(/ı/g, "i").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

const stripPartLabels = value => String(value || "")
  .replace(/\\b(?:EGZOZ|SALYANGOZ(?:U)?|MAN[Iİ]FOLDU?|CHRA|KARTU[SŞ]|WASTEGATE|ACTUATOR|AKTÜATÖR|KOMPLE\\s+TURBO|TURBO[SŞ]ARJ|TURBO|ORJ[Iİ]NAL|YEN[Iİ]LENM[Iİ]Ş|REV[Iİ]ZYONLU|ALT\\s*KASA|ALTKASA|ÇİFT)\\b/gi, " ")
  .replace(/\\s+/g, " ").trim().replace(/^[\\s\\-–/]+|[\\s\\-–/]+$/g, "");

const genericModel = /^(?:EGZOZ|EGZOZ SALYANGOZU|SALYANGOZ(?:U)?|MAN[Iİ]FOLDU?|CHRA|KARTU[SŞ]|WASTEGATE|ACTUATOR|AKTÜATÖR|KOMPLE TURBO|TURBO|ELEKTRON[Iİ]K ACTUATOR D[Iİ]ŞL[Iİ]S[Iİ]|ŞAS[Iİ])$/i;
const usedSlugs = new Set(live.map(p => slugify(p.slug)));
const stats = { excludedPakTurboPT: 0, removedSourceUrls: 0, cleanedVehicleModels: 0, blankVehicleModels: 0, clearedUnverifiedTurboCodes: 0, resolvedSlugCollisions: 0, droppedInvalidRows: 0 };

const imported = [];
for (const row of source) {
  const p = { ...row };
  if (!p.title || !p.slug) { stats.droppedInvalidRows++; continue; }
  const code = String(p.productCode || p.turboCode || "").trim().toUpperCase();
  if (code.startsWith("PT")) { stats.excludedPakTurboPT++; continue; }

  if (p.sourceUrl || p.url) stats.removedSourceUrls++;
  delete p.sourceUrl; delete p.sourcePage; delete p.url; delete p.imageUrl;
  delete p.price; delete p.priceText; delete p.stock; delete p.stockStatus;

  const oldModel = p.vehicleModel || "";
  const cleanedModel = stripPartLabels(oldModel);
  if (cleanedModel !== oldModel) stats.cleanedVehicleModels++;
  p.vehicleModel = genericModel.test(cleanedModel) ? "" : cleanedModel;
  if (!p.vehicleModel) stats.blankVehicleModels++;

  if (/^Şasi\\s*\\/\\s*turbo etiketiyle doğrulayın$/i.test(p.turboCode || "")) {
    p.turboCode = ""; stats.clearedUnverifiedTurboCodes++;
  }

  p.category = p.category || "Sıfır Turbo";
  p.subCategory = String(p.subCategory || "Komple Turbo").normalize("NFKD").replace(/[\\u0300-\\u036f]/g, "");
  p.image = "assets/temsiliturbo.svg";
  p.imageAlt = "Temsili turboşarj görseli";

  const base = slugify(p.slug) || slugify(p.title);
  let candidate = base, suffix = 2;
  while (usedSlugs.has(candidate)) candidate = base + "-" + suffix++;
  if (candidate !== base) stats.resolvedSlugCollisions++;
  p.slug = candidate;
  usedSlugs.add(candidate);
  imported.push(p);
}

const merged = [...live, ...imported];
const report = {
  package: "OtoTurbo staged catalogue import preview",
  createdAt: new Date().toISOString(),
  existingProductsPreserved: live.length,
  importedProducts: imported.length,
  totalProducts: merged.length,
  ...stats,
  duplicateBuildSlugs: merged.length - new Set(merged.map(p => slugify(p.slug))).size,
  representativeImage: "assets/temsiliturbo.svg",
  externalSourceImagesImported: 0,
  pricesImported: 0,
  stockImported: 0,
  missingVehicleBrand: imported.filter(p => !p.vehicleBrand).length,
  missingVehicleModel: imported.filter(p => !p.vehicleModel).length,
  missingEngine: imported.filter(p => !p.engine).length,
  missingTurboCode: imported.filter(p => !p.turboCode).length,
  missingOEM: imported.filter(p => !Array.isArray(p.oemNumbers) || !p.oemNumbers.length).length,
  status: "PREVIEW ONLY — production data/products.json is not changed. Approval is required before publishing."
};

fs.writeFileSync("data/products-import-preview.json", JSON.stringify(merged), "utf8");
fs.writeFileSync("data/products-import-preview-report.json", JSON.stringify(report, null, 2), "utf8");
console.log(JSON.stringify(report, null, 2));
