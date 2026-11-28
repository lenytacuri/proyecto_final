"use strict";
const $ = (id) => document.getElementById(id);
const lookup = $("lookup");
const prediction = $("prediction");
let current = null;

function status(message, error = false) {
  $("status").textContent = message;
  $("status").dataset.error = String(error);
}

async function request(path, options) {
  const response = await fetch(`/api${path}`, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = Array.isArray(data.detail)
      ? data.detail.map((item) => item.msg).join(". ")
      : data.detail;
    throw new Error(message || `No se pudo completar la consulta (HTTP ${response.status}).`);
  }
  return data;
}

function updateRoles() {
  const pair = current.pairs[Number($("pair").value)];
  $("ligand").replaceChildren(...pair.map((chain) => new Option(chain, chain)));
}

$("pdb").addEventListener("input", () => {
  current = null;
  prediction.hidden = true;
  $("result").hidden = true;
  status("");
});
$("pair").addEventListener("change", updateRoles);

lookup.addEventListener("submit", async (event) => {
  event.preventDefault();
  current = null;
  prediction.hidden = true;
  $("result").hidden = true;
  const pdb = $("pdb").value.trim().toUpperCase();
  const button = lookup.querySelector("button");
  button.disabled = $("pdb").readOnly = true;
  status("Buscando cadenas en RCSB…");
  try {
    current = await request(`/pdb/${encodeURIComponent(pdb)}/cadenas`);
    if (!current.pairs.length) {
      status("La estructura no contiene dos cadenas proteicas con coordenadas utilizables.", true);
      return;
    }
    $("pair").replaceChildren(...current.pairs.map((pair, i) => new Option(pair.join(" – "), String(i))));
    updateRoles();
    prediction.hidden = false;
    status(`${current.pdb_id} · ${current.pairs.length} pares disponibles`);
  } catch (error) {
    status(error.message, true);
  } finally {
    button.disabled = $("pdb").readOnly = false;
  }
});

prediction.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!current) return;
  const pair = current.pairs[Number($("pair").value)];
  const ligand = $("ligand").value;
  const receptor = pair.find((chain) => chain !== ligand);
  const buttons = [...document.querySelectorAll("button")];
  const controls = [$("pair"), $("ligand"), ...buttons];
  controls.forEach((control) => { control.disabled = true; });
  $("pdb").readOnly = true;
  $("result").hidden = true;
  status("Calculando y registrando la predicción…");
  try {
    const result = await request("/predecir", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pdb_id: current.pdb_id, ligand_chains: [ligand], receptor_chains: [receptor] }),
    });
    $("score").textContent = new Intl.NumberFormat("es", { maximumFractionDigits: 3 }).format(result.pkd);
    $("detail").textContent = `${result.pdb_id} · Ligando ${ligand} · Receptor ${receptor} · ${result.fallback_used ? "Respaldo DummyMean" : `Modelo v${result.model_version}`}`;
    $("decision").textContent = result.fallback_used
      ? "Revisión manual. Se usó la media de entrenamiento como respaldo."
      : "La prioridad se determina al ordenar los candidatos del lote.";
    $("receipt").textContent = `ID de predicción: ${result.prediction_id}`;
    $("result").hidden = false;
    status("Predicción registrada.");
  } catch (error) {
    status(error.message, true);
  } finally {
    controls.forEach((control) => { control.disabled = false; });
    $("pdb").readOnly = false;
  }
});

let batchTimer;
let batchGeneration = 0;
let evaluationBatchId = null;

function resetBatchDetails() {
  evaluationBatchId = null;
  $("batch-candidates").hidden = $("batch-ranking-details").hidden = true;
  $("batch-ranking-details").open = false;
  $("batch-candidates-rows").replaceChildren();
  $("label-upload").hidden = true;
  $("label-upload").reset();
  $("label-context").textContent = "Cuando esté listo el ranking, podrás cargar los pKd experimentales del lote para que Kestra evalúe el modelo.";
  $("label-status").textContent = "";
  $("batch-criterion").hidden = $("batch-model").hidden = true;
}

function showBatchDetails(batch, ranked) {
  const selected = ranked.filter((row) => row.prioritario);
  const cutoff = selected.at(-1)?.pkd;
  const rows = selected.map((prediction) => {
    const tr = document.createElement("tr");
    for (const value of [
      prediction.pdb_id,
      prediction.input.ligand_chains.join(";"),
      prediction.input.receptor_chains.join(";"),
      prediction.pkd.toLocaleString("es", {minimumFractionDigits: 3, maximumFractionDigits: 3}),
    ]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      tr.append(cell);
    }
    return tr;
  });
  $("batch-candidates-rows").replaceChildren(...rows);
  $("batch-candidates").hidden = batch.status !== "completed";
  $("batch-no-candidates").hidden = rows.length > 0;
  $("batch-table-wrap").hidden = rows.length === 0;
  $("batch-ranking-details").hidden = false;
  $("batch-criterion").textContent = cutoff === undefined
    ? "No se asignó un corte de priorización a este lote."
    : `Criterio: los ${selected.length} pKd predichos más altos de ${ranked.length} predicciones válidas (20 % redondeado hacia abajo). Corte del lote: pKd ${cutoff.toLocaleString("es", {maximumFractionDigits: 6})}, el último valor priorizado. Si hay empate en el corte, se usa el orden del CSV.`;
  const models = [...new Map(ranked.map((row) => [row.run_id, row])).values()];
  $("batch-model").textContent = models.length
    ? models.map(({model_version, run_id}) => {
        const family = run_id === "72fe83523ad74823a97ba08087442c50" ? "SVR · " : "";
        return `${family}protein-affinity-modelo v${model_version} · run ${run_id}`;
      }).join(" | ")
    : "Este lote no tiene predicciones del modelo para ordenar.";
  $("batch-criterion").hidden = $("batch-model").hidden = false;
  if (batch.status === "completed" && ranked.length) {
    evaluationBatchId = batch.batch_id;
    $("label-context").textContent = `Lote ${batch.batch_id}. Las etiquetas se usan para evaluar el ranking guardado. Un pKd experimental ≥ 7 cuenta como acierto entre los priorizados.`;
    $("label-upload").hidden = false;
  }
}
function monitorBatch(id) {
  clearTimeout(batchTimer);
  const generation = ++batchGeneration;
  resetBatchDetails();
  const output = $("batch-status");
  const listing = $("batch-ranking");
  listing.replaceChildren();
  output.textContent = "Consultando lote…";
  async function poll() {
    try {
      const batch = await request(`/lotes/${encodeURIComponent(id)}`);
      if (generation !== batchGeneration) return;
      if (["queued", "running"].includes(batch.status)) {
        const progress = batch.result;
        output.textContent = Number.isInteger(progress?.processed)
          ? `Procesadas ${progress.processed} de ${progress.total} filas. Puedes volver con el ID del lote.`
          : "Lote en proceso. Puedes volver con su ID.";
        batchTimer = setTimeout(poll, 5000);
        return;
      }
      const result = batch.result || {};
      const ranked = result.ranking || [];
      output.textContent = result.message ||
        `${batch.status === "completed" ? "Lote procesado" : "Lote finalizado con errores"} · ${ranked.length} predicciones · ${result.selected || 0} prioritarias · ${(result.review || []).length} en revisión · ${(result.errors || []).length} errores`;
      if (result.mixed_model_versions) output.textContent += " · Versiones mixtas: sin priorización";
      showBatchDetails(batch, ranked);
      for (const row of ranked) {
        const item = document.createElement("li");
        const score = row.pkd.toLocaleString("es", {maximumFractionDigits: 3});
        item.textContent = `${row.pdb_id} · ${row.input.ligand_chains.join(";")} – ${row.input.receptor_chains.join(";")} · pKd ${score}${row.prioritario ? " · Prioritario" : ""}`;
        listing.append(item);
      }
      for (const row of [...(result.review || []), ...(result.errors || [])]) {
        const item = document.createElement("li");
        item.textContent = `Fila ${row.row} · ${row.pdb_id} · ${row.error || "Revisión manual (respaldo)"}`;
        listing.append(item);
      }
    } catch (error) {
      if (generation === batchGeneration) output.textContent = error.message;
    }
  }
  poll();
}
$("batch-upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button");
  clearTimeout(batchTimer);
  ++batchGeneration;
  resetBatchDetails();
  $("batch-ranking").replaceChildren();
  button.disabled = true;
  $("batch-status").textContent = "Registrando lote…";
  try {
    const result = await request($("batch-drift").checked ? "/lotes?drift_demo=true" : "/lotes", {
      method: "POST", headers: {"Content-Type": "text/csv"},
      body: $("batch-file").files[0],
    });
    $("batch-id").value = result.batch_id;
    monitorBatch(result.batch_id);
  } catch (error) {
    $("batch-status").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
$("batch-lookup").addEventListener("submit", (event) => {
  event.preventDefault();
  monitorBatch($("batch-id").value.trim());
});

$("label-upload").addEventListener("submit", async (event) => {
  event.preventDefault();
  const id = evaluationBatchId;
  const generation = batchGeneration;
  const output = $("label-status");
  if (!id) {
    output.textContent = "Ingresa primero el ID del lote.";
    return;
  }
  const button = event.currentTarget.querySelector("button");
  button.disabled = true;
  try {
    const route = `/lotes/${encodeURIComponent(id)}`;
    await request(`${route}/etiquetas`, {
      method: "POST", headers: {"Content-Type": "text/csv"},
      body: $("label-file").files[0],
    });
    if (generation !== batchGeneration) return;
    output.textContent = "Etiquetas guardadas. Kestra está evaluando el ranking.";
    for (let attempt = 0; attempt < 30; attempt++) {
      const {metrics} = await request(`${route}/evaluacion`);
      if (generation !== batchGeneration) return;
      if (metrics) {
        const rmse = metrics.rmse === null ? "sin predicciones evaluables" : metrics.rmse.toFixed(3);
        output.textContent = `RMSE: ${rmse} · Aciertos: ${metrics.hits}/${metrics.selected}${metrics.alert ? " · Alerta de desempeño" : ""}`;
        if (metrics.reentrenamiento) {
          const {champion, challenger, challenger_version, margin, recommend} = metrics.reentrenamiento;
          output.textContent += ` · SVR actual: RMSE ${champion.rmse.toFixed(3)}, ${champion.hits}/${champion.selected} aciertos. Candidato v${challenger_version}: RMSE ${challenger.rmse.toFixed(3)}, ${challenger.hits}/${challenger.selected} aciertos. Margen: ${(100 * margin).toFixed(2)} puntos. ${recommend ? "Recomendado para aprobación humana." : "Se recomienda conservar el champion."}`;
          return;
        }
        if (metrics.reentrenamiento_estado === "failed") {
          output.textContent += " · Falló el reentrenamiento. Consulta la ejecución en Kestra.";
          return;
        }
        if (metrics.reentrenamiento_estado !== "pending") return;
        output.textContent += " · Reentrenamiento en curso.";
      }
      await new Promise((resolve) => setTimeout(resolve, 4000));
    }
    output.textContent = "Kestra sigue ejecutando la evaluación.";
  } catch (error) {
    if (generation === batchGeneration) output.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
