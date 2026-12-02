export class ErrorResumen extends Error {}

const csvInvalido = () => new ErrorResumen('El visual no devolvió un CSV verificable de Power BI.');

// Admitir BOM, CRLF y comillas escapadas, sin partir nombres por comas o saltos de línea.
export function leerTablaCsv(datos: string, limite: number, diagnostico?: { separador: ',' | ';' | '\t' }) {
  if (!datos || datos.length > limite) throw csvInvalido();
  const filas: string[][] = [];
  let fila: string[] = [], campo = '';
  let entreComillas = false, cerrado = false;
  const terminarCampo = () => { fila.push(campo); campo = ''; cerrado = false; };
  const terminarFila = () => { terminarCampo(); filas.push(fila); fila = []; };
  const contenido = datos.replace(/^\uFEFF/, '');

  for (let i = 0; i < contenido.length; i++) {
    const letra = contenido[i];
    if (entreComillas) {
      if (letra !== '"') campo += letra;
      else if (contenido[i + 1] === '"') { campo += '"'; i++; }
      else { entreComillas = false; cerrado = true; }
    } else if (letra === (diagnostico?.separador ?? ',')) terminarCampo();
    else if (letra === '\r' || letra === '\n') {
      if (letra === '\r' && contenido[i + 1] === '\n') i++;
      terminarFila();
    } else if (cerrado) throw csvInvalido();
    else if (letra === '"') {
      if (campo) throw csvInvalido();
      entreComillas = true;
    } else campo += letra;
  }
  if (entreComillas) throw csvInvalido();
  terminarFila();

  const [cabeceras, ...resto] = filas.filter(partes => partes.some(parte => parte.trim()));
  const nombres = cabeceras?.map(nombre => nombre.trim().toLowerCase()) ?? [];
  if (!nombres.length || (!diagnostico && (nombres.some(nombre => !nombre) || new Set(nombres).size !== nombres.length))) throw csvInvalido();
  let pie = false;
  const registros = resto.filter(registro => {
    const soloPrimera = registro.slice(1).every(celda => !celda.trim());
    if (soloPrimera && /^(?:filtros aplicados|applied filters)\s*:/i.test(registro[0].trim())) pie = true;
    if (pie && soloPrimera) return false;
    if (pie || registro.length !== nombres.length) throw csvInvalido();
    return true;
  });
  return { nombres, registros };
}

// Convertir únicamente el formato español explícito observado. Nunca adivinar la escala.
export function leerMedidaVisible(valor: string, unidad: 'eur' | 'pct'): number | null {
  const limpio = valor.trim().replace(/^−/, '-');
  if (!limpio) return null;
  const simbolo = unidad === 'eur' ? '€' : '%';
  if (!limpio.endsWith(simbolo)) throw csvInvalido();
  const magnitud = limpio.slice(0, -1).trimEnd();
  const partes = /^(-?)(\d+|\d{1,3}(?:\.\d{3})+)(?:,(\d{1,2}))?$/.exec(magnitud);
  if (!partes) throw csvInvalido();
  const entero = partes[2].replaceAll('.', '');
  const escalado = Number(entero + (partes[3] ?? '').padEnd(2, '0'));
  if (!Number.isSafeInteger(escalado) || escalado > 999_999_999_999_999) throw csvInvalido();
  return partes[1] && escalado ? -escalado : escalado;
}
