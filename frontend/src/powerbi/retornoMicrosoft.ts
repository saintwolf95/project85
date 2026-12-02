import { broadcastResponseToMainFrame } from '@azure/msal-browser/redirect-bridge';

void broadcastResponseToMainFrame().catch(() => {
  const estado = document.getElementById('estado');
  if (estado) estado.textContent = 'No se pudo completar la conexión con Microsoft. Cierra esta ventana y vuelve a intentarlo.';
});
