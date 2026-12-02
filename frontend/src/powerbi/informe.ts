export const idInforme = '83ee2612-d43c-48d0-b449-3224b90a8ec1';
export const idTenant = '8b9c9c3e-8efa-4ffd-944b-f0999a874cca';
export const enlaceInforme = `https://app.powerbi.com/reportEmbed?reportId=${idInforme}&autoAuth=true&ctid=${idTenant}&actionBarEnabled=true`;

export type ConfiguracionPiloto = {
  cliente: string;
  informeId: string;
  pagina: string;
  tituloPagina: '05 Ventas Det.' | 'Prueba Copilot';
  visual: string;
  visualClientes?: string;
  enlace: string;
};

export function configurarPiloto(empresa: number | undefined, entorno: Record<string, string | boolean | undefined> = import.meta.env): ConfiguracionPiloto | null {
  const texto = (clave: string) => {
    const valor = entorno[clave];
    return typeof valor === 'string' ? valor.trim() : '';
  };
  const cliente = texto('VITE_POWERBI_PILOTO_CLIENTE');
  const pagina = texto('VITE_POWERBI_PILOTO_PAGINA');
  const visual = texto('VITE_POWERBI_PILOTO_VISUAL');
  const visualClientes = texto('VITE_POWERBI_PILOTO_VISUAL_CLIENTES');
  const enlace = texto('VITE_POWERBI_PILOTO_ENLACE');
  if (entorno.VITE_POWERBI_PILOTO_ACTIVO !== 'true' || !empresa || String(empresa) !== entorno.VITE_POWERBI_PILOTO_EMPRESA ||
      !cliente || !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(cliente) || !pagina || !visual || !enlace ||
      visualClientes === visual) return null;

  try {
    // Aceptar solo el informe y el dominio aprobados, sin autenticación automática del visor simple.
    const url = new URL(enlace);
    if (url.origin !== 'https://app.powerbi.com' || url.pathname !== '/reportEmbed' || url.username || url.password ||
        url.searchParams.getAll('reportId').length !== 1 || url.searchParams.get('reportId')?.toLowerCase() !== idInforme) return null;
    const aprobada = new URL('https://app.powerbi.com/reportEmbed');
    aprobada.searchParams.set('reportId', idInforme);
    aprobada.searchParams.set('ctid', idTenant);
    const grupo = url.searchParams.get('groupId');
    if (grupo && /^[0-9a-f-]{36}$/i.test(grupo)) aprobada.searchParams.set('groupId', grupo);
    return {
      cliente, informeId: idInforme, pagina, tituloPagina: '05 Ventas Det.',
      visual, visualClientes: visualClientes || undefined, enlace: aprobada.toString(),
    };
  } catch {
    return null;
  }
}
