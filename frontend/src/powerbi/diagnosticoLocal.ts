import { BrowserCacheLocation, PublicClientApplication } from '@azure/msal-browser';
import { models } from 'powerbi-client';
import type { Report } from 'powerbi-client';
import { idInforme, idTenant } from './informe.ts';
import { paginaDiagnostico, probarVisual } from './pruebaVisual.ts';
import { paginaCopia, prepararEnlaceCopia } from './copiaDiagnostico.ts';
import { capturarResumen } from './fuenteResumen.ts';
import { fuenteInforme } from './fuenteSdk.ts';
import { ErrorResumen, etiquetaPeriodo } from './resumenVista.ts';
import { eventosCambioVista } from './estadoVista.ts';

const conectar = document.querySelector<HTMLButtonElement>('#conectar')!;
const comprobar = document.querySelector<HTMLButtonElement>('#comprobar')!;
const estado = document.querySelector<HTMLElement>('#estado')!;
const host = document.querySelector<HTMLElement>('#informe')!;
const cliente = import.meta.env.VITE_POWERBI_DIAGNOSTICO_CLIENTE;
const entradaCopia = document.querySelector<HTMLInputElement>('#copia')!;
const scopes = ['https://analysis.windows.net/powerbi/api/Report.Read.All'];
const mensajes = {
  lectura: 'Lectura admitida: el SDK devolvió una fila con la columna Ventas. No se mostraron ni guardaron sus datos.',
  'sin-filas': 'Power BI no devolvió filas. La compatibilidad con las medidas sigue sin confirmar.',
  'csv-no-verificado': 'Power BI respondió, pero el formato no coincide con un CSV reconocible.',
  'ventas-no-identificada': 'Power BI devolvió una fila, pero no identificamos una única columna Ventas.',
  'ventas-sin-importe': 'La columna Ventas llegó, pero la fila de prueba no contiene un importe reconocible.',
  'varias-filas': 'Power BI devolvió más de una fila pese al límite solicitado. La lectura no se ha validado.',
  'lectura-rechazada': 'Power BI rechazó la exportación desde el SDK. La exportación manual no verifica esta vía.',
  'visual-no-encontrado': 'No encontramos la tabla de ventas por PM en la página prevista.',
};

async function preparar() {
  if (!import.meta.env.DEV || location.origin !== 'http://localhost:4000' ||
      typeof cliente !== 'string' || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(cliente)) {
    estado.textContent = 'Este diagnóstico solo está disponible en localhost:4000 con el ID de aplicación configurado.';
    return;
  }
  const oauth = new PublicClientApplication({
    auth: { clientId: cliente, authority: `https://login.microsoftonline.com/${idTenant}`, redirectUri: `${location.origin}/powerbi-auth.html` },
    cache: { cacheLocation: BrowserCacheLocation.MemoryStorage },
  });
  await oauth.initialize();
  estado.textContent = 'Pulsa «Conectar con Microsoft» y elige tu cuenta corporativa.';
  conectar.disabled = false;
  let informe: Report | undefined;
  let revisando = false;
  let esCopia = false;
  let revision = 0;
  const sdk = window.powerbi;
  entradaCopia.addEventListener('input', () => {
    comprobar.disabled = true;
    estado.textContent = 'Pulsa «Conectar con Microsoft» para abrir el enlace indicado.';
  });
  conectar.addEventListener('click', async () => {
    const enlace = entradaCopia.value.trim();
    const copia = enlace ? prepararEnlaceCopia(enlace) : null;
    if (enlace && !copia) {
      estado.textContent = 'Introduce el enlace privado del informe de prueba, distinto del informe original.';
      return;
    }
    conectar.disabled = true;
    comprobar.disabled = true;
    entradaCopia.disabled = true;
    estado.textContent = 'Conectando con Microsoft…';
    try {
      const credencial = await oauth.acquireTokenPopup({ scopes, prompt: 'select_account' });
      if (!credencial.accessToken) throw new Error();
      sdk.reset(host);
      const url = new URL('https://app.powerbi.com/reportEmbed');
      url.searchParams.set('reportId', idInforme);
      url.searchParams.set('ctid', idTenant);
      esCopia = !!copia;
      const sesion = sdk.embed(host, {
        type: 'report', id: copia?.id ?? idInforme, embedUrl: copia?.url ?? url.toString(),
        tokenType: models.TokenType.Aad, permissions: models.Permissions.Read, accessToken: credencial.accessToken,
      }) as Report;
      informe = sesion;
      await new Promise<void>((resolver, rechazar) => {
        const espera = window.setTimeout(rechazar, 25_000);
        sesion.on('loaded', () => { window.clearTimeout(espera); resolver(); });
        sesion.on('error', () => { window.clearTimeout(espera); rechazar(); });
      });
      const titulo = esCopia ? paginaCopia.titulo : paginaDiagnostico;
      const paginas = (await sesion.getPages()).filter(pagina =>
        pagina.displayName.trim() === titulo && (!esCopia || pagina.name === paginaCopia.id));
      if (paginas.length !== 1) {
        estado.textContent = `El informe abrió, pero no encontramos la página «${titulo}» de la copia revisada.`;
        return;
      }
      for (const evento of eventosCambioVista) {
        sesion.on(evento, () => { if (informe === sesion) revision++; });
      }
      if (!paginas[0].isActive) await paginas[0].setActive();
      comprobar.disabled = false;
      estado.textContent = 'Informe conectado. Cuando terminen de cargar las tablas, pulsa «Comprobar lectura».';
    } catch {
      estado.textContent = 'No se pudo completar la conexión con Microsoft o cargar el informe. Si se solicita aprobación, no amplíes los permisos: avísame del mensaje.';
      informe = undefined;
      sdk.reset(host);
    } finally { conectar.disabled = false; entradaCopia.disabled = false; }
  });
  comprobar.addEventListener('click', async () => {
    if (!informe || revisando) return;
    revisando = true;
    comprobar.disabled = true;
    conectar.disabled = true;
    entradaCopia.disabled = true;
    estado.textContent = 'Comprobando exportación resumida…';
    try {
      if (esCopia) {
        const sesion = informe;
        const revisionInicial = revision;
        const { resumen } = await capturarResumen(
          fuenteInforme(sesion, [paginaCopia.totales, paginaCopia.clientes]), paginaCopia.id, paginaCopia.totales,
          () => informe === sesion && revision === revisionInicial, paginaCopia.clientes, paginaCopia.titulo,
        );
        const ventas = resumen.indicadores[0];
        const periodo = `Período: ${etiquetaPeriodo(resumen)}. Fechas efectivas: ${resumen.actual.inicio} a ${resumen.actual.corte}.`;
        estado.textContent = ventas.actual === null || ventas.anterior === null
          ? `Totales verificados. No se leyó el ranking porque no hay ventas comparables. ${periodo}`
          : `Lectura conjunta verificada: totales y ${resumen.impactos.length} impactos comparables. ${periodo}`;
        return;
      }
      const pagina = await informe.getActivePage();
      if (pagina.displayName.trim() !== paginaDiagnostico) {
        estado.textContent = 'Vuelve a «05 Ventas Det.» y repite la prueba.';
        return;
      }
      const resultado = await probarVisual(await pagina.getVisuals(), async visual =>
        (await visual.exportData(models.ExportDataType.Summarized, 1)).data);
      estado.textContent = mensajes[resultado];
    } catch (error) {
      estado.textContent = error instanceof ErrorResumen
        ? error.message
        : 'No pudimos comprobar la lectura. Espera a que termine de cargar la página y reintenta.';
    } finally {
      revisando = false;
      comprobar.disabled = false;
      conectar.disabled = false;
      entradaCopia.disabled = false;
    }
  });
}

void preparar().catch(() => { estado.textContent = 'No se pudo preparar la conexión local.'; });
