export type Me = {
  user_id: string;
  tenant_id: string;
  workspace_id: string;
  role: string;
};
export type LoginConfig = {
  demo: boolean;
  issuer: string;
  clientId: string;
  audience: string;
  scope: string;
};
export type Library = { id: string; title: string; visibility: string };
export type DocumentItem = {
  id: string;
  title: string;
  knowledge_id: string;
  version: number;
  latest_version: number;
  error: string | null;
  visibility: string;
  owner_id: string;
  status: string;
  created_at: string;
};
export type Citation = {
  document_id: string;
  title: string;
  version: number;
  location: string;
  text: string;
  url: string;
};
export type Question = {
  id: string;
  question: string;
  answer: string;
  error?: string;
  status: string;
  citations: Citation[];
};
export type Fields = {
  number: string;
  supplier: string;
  date: string;
  amount: string;
  currency: string;
};
export type Voucher = {
  id: string;
  filename: string;
  extracted_fields: Partial<Fields>;
  fields: Fields;
  status: string;
  issues: string[];
  error: string | null;
  created_at: string;
  reviewed_by: string | null;
};
export type Run = {
  cost_cny: string | null;
  price_version: string;
  id: string;
  kind: string;
  status: string;
  release_id: string;
  model_alias: string;
  input_tokens: number;
  output_tokens: number;
  created_at: string;
};
export type Release = {
  id: string;
  prompt: string;
  model_alias: string;
  tools: string[];
  knowledge_ids: string[];
  created_at: string;
};
export type Releases = { active_id: string | null; releases: Release[] };
export type Usage = {
  priced_runs: number;
  metered_cost_cny: string | null;
  period: string;
  runs: number;
  input_tokens: number;
  output_tokens: number;
  limit: number;
};
export type Audit = {
  id: string;
  action: string;
  resource: string;
  user_id: string;
  created_at: string;
};
export type Section =
  | "home"
  | "projects"
  | "notebooks"
  | "workflow"
  | "chat"
  | "documents"
  | "vouchers"
  | "experiments"
  | "storyboards"
  | "marketplace"
  | "runs"
  | "admin";
