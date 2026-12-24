import { useCallback, useEffect, useState } from "react";
import { access, AuditEvent, Mapping, Org, PeoplePage, Person } from "../../api";
import { usePageState } from "../ui";

/** One page of the organization's people; ``load`` reads it again after a change. */
export function usePeople(org: Org, pager: ReturnType<typeof usePageState>, query: string, status: string) {
  const [data, setData] = useState<PeoplePage | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    setError(null);
    access
      .people(org.org_id, pager.size, pager.offset, query, status === "all" ? "" : status)
      .then(setData)
      .catch((e) => {
        setError(e);
        setData({ people: [], total: 0, counts: { people: 0, invited: 0, suspended: 0 }, has_org_admin: true, manage: null });
      });
  }, [org.org_id, pager.size, pager.offset, query, status]);
  useEffect(load, [load]);
  return { data, error, load };
}

/** One page of the people who hold a platform role; ``load`` reads it again. */
export function usePlatformPeople(pager: ReturnType<typeof usePageState>) {
  const [rows, setRows] = useState<Person[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    access
      .platformPeople(pager.size, pager.offset)
      .then((r) => {
        setRows(r.people);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [pager.size, pager.offset]);
  useEffect(load, [load]);
  return { rows, total, error, load };
}

/** The organization's group mappings; ``load`` reads them again. */
export function useGroupMappings(org: Org) {
  const [rows, setRows] = useState<Mapping[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    access
      .mappings(org.org_id)
      .then(setRows)
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [org.org_id]);
  useEffect(load, [load]);
  return { rows, error, setError, load };
}

/** One page of the organization's audit events. */
export function useAuditEvents(org: Org, pager: ReturnType<typeof usePageState>) {
  const [rows, setRows] = useState<AuditEvent[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    access
      .audit(pager.size, pager.offset, org.org_id)
      .then((r) => {
        setRows(r.events);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [org.org_id, pager.size, pager.offset]);
  return { rows, total, error };
}

/** One page of the organizations, read once somebody is signed in. */
export function useOrganizations(pager: ReturnType<typeof usePageState>, signedIn: boolean | undefined) {
  const [rows, setRows] = useState<Org[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const load = useCallback(() => {
    access
      .orgs(pager.size, pager.offset)
      .then((r) => {
        setRows(r.orgs);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [pager.size, pager.offset]);
  useEffect(() => {
    if (signedIn) load();
  }, [load, signedIn]);
  return { rows, total, error, load };
}
