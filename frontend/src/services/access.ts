import { api } from './api';

export interface AccessUser {
  id: number;
  nombre: string;
  email: string;
  es_admin: boolean;
  secciones: string[];
}

export interface AccessProfile extends AccessUser {
  empresa: string;
  empresa_id?: number;
}

export const getAccessProfile = async (signal?: AbortSignal): Promise<AccessProfile> =>
  (await api.get('/access/me', { signal })).data;

export const getAccessUsers = async (signal?: AbortSignal): Promise<{
  usuarios: AccessUser[];
  catalogo: { id: string; nombre: string }[];
}> => (await api.get('/access/users', { signal })).data;

export const updateUserAccess = async (id: number, secciones: string[]): Promise<AccessUser> =>
  (await api.put(`/access/users/${id}`, { secciones })).data;

export const linkAccessUser = async (identity: { nombre: string; email: string; uid: string }): Promise<AccessUser> =>
  (await api.post('/access/users', identity)).data;
