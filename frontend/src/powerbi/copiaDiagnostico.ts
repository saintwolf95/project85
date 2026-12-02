import { idInforme, idTenant } from './informe.ts';
import type { ConfiguracionPiloto } from './informe.ts';

// Identificadores comprobados en la copia PBIX guardada. Solo se usan en localhost.
export const paginaCopia = {
  id: '879cf091c19e3ed5677d',
  titulo: 'Prueba Copilot',
  totales: 'b8fa6055f78ba9ca4a3f',
  clientes: 'b51e16e3a891c6e412eb',
} as const;

const uuid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}';

export function configurarCopiaLocal(enlace: string, cliente: unknown, desarrollo: boolean, origen: string): ConfiguracionPiloto | null {
  if (!desarrollo || origen !== 'http://localhost:4000' || typeof cliente !== 'string' ||
      !new RegExp(`^${uuid}$`, 'i').test(cliente)) return null;
  const copia = prepararEnlaceCopia(enlace);
  if (!copia) return null;
  return {
    cliente, informeId: copia.id, enlace: copia.url, pagina: paginaCopia.id, tituloPagina: paginaCopia.titulo,
    visual: paginaCopia.totales, visualClientes: paginaCopia.clientes,
  };
}

export function prepararEnlaceCopia(enlace: string): { id: string; url: string } | null {
  try {
    const url = new URL(enlace.trim());
    if (url.origin !== 'https://app.powerbi.com' || url.username || url.password) return null;
    const ruta = new RegExp(`^/groups/(me|${uuid})/reports/(${uuid})(?:/[^/]+)?/?$`, 'i').exec(url.pathname);
    const incrustado = url.pathname === '/reportEmbed' && url.searchParams.getAll('reportId').length === 1;
    const id = (ruta?.[2] ?? (incrustado ? url.searchParams.get('reportId') : ''))?.toLowerCase();
    if (!id || id === idInforme || !new RegExp(`^${uuid}$`).test(id)) return null;
    if (url.searchParams.has('ctid') && url.searchParams.get('ctid')?.toLowerCase() !== idTenant) return null;
    const privado = new URL('https://app.powerbi.com/reportEmbed');
    privado.searchParams.set('reportId', id);
    privado.searchParams.set('ctid', idTenant);
    const grupo = ruta?.[1] ?? url.searchParams.get('groupId');
    if (grupo && new RegExp(`^${uuid}$`, 'i').test(grupo)) privado.searchParams.set('groupId', grupo);
    return { id, url: privado.toString() };
  } catch {
    return null;
  }
}
