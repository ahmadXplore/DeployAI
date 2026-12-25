export type Analysis = {
  framework: string;
  supported: boolean;
  package_manager: string | null;
  install_command: string | null;
  build_command: string | null;
  output_directory: string;
  confidence: number;
  warnings: string[];
  source_directory: string | null;
  available_scripts: string[];
};

export type BuildConfig = {
  install_command: string | null;
  build_script: string | null;
  test_script: string | null;
  output_directory: string;
  updated_at?: string;
};

export type BuildConfigSuggestion = {
  provider: AIProvider;
  project_id: string;
  rationale: string;
  current_config: BuildConfig;
  suggested_config: BuildConfig;
  requires_user_approval: boolean;
};

export type BuildStage = {
  name: string;
  status: string;
  started_at?: string | null;
  finished_at?: string | null;
  exit_code?: number | null;
  log: string;
  error: string | null;
};

export type DeploymentEnvironment = "production" | "preview";

export type Deployment = {
  id: string;
  project_name: string;
  branch: string;
  status: string;
  created_at?: string;
  finished_at?: string | null;
  deployment_url: string | null;
  error: string | null;
  log: string;
  verification_status?: string | null;
  http_status?: number | null;
  verified_at?: string | null;
  rollback_from_deployment_id?: string | null;
};

export type DomainRecord = {
  id: string;
  project_id: string;
  pages_project_name: string;
  hostname: string;
  cname_target: string;
  provider_status: string;
  verification_status: string;
  ssl_status: string;
  verification_data: {
    cname_target?: string;
    validation_method?: string | null;
    txt_name?: string | null;
    txt_value?: string | null;
  };
  verification_error: string | null;
  created_at: string;
  updated_at: string;
  verified_at: string | null;
};

export type EnvVarScope = "all" | "production" | "preview";

export type EnvVarRecord = {
  id: string;
  project_id: string;
  key: string;
  masked_value: string;
  environment: EnvVarScope;
  created_at: string;
  updated_at: string;
};

export type AuditEvent = {
  id: string;
  project_id: string | null;
  action: string;
  metadata: Record<string, unknown>;
  created_at: string;
};

export type Build = {
  id: string;
  project_id?: string;
  status: string;
  current_stage: string | null;
  created_at?: string;
  started_at?: string | null;
  finished_at?: string | null;
  error: string | null;
  commit_sha?: string | null;
  cancel_requested: boolean;
  artifact_available: boolean;
  artifact_url: string | null;
  stages: BuildStage[];
  deployments: Deployment[];
};

export type AIProvider = "ollama" | "groq";

export type AIStatus = Record<AIProvider, { configured: boolean; model: string }>;

export type WorkerStatus = {
  state: string;
  message: string;
};

export type CloudflareStatus = {
  configured: boolean;
  source?: "byo" | "server" | "none";
  message: string;
};

export type ProviderConnection = {
  id: string;
  provider: string;
  account_id: string;
  masked_token: string;
  label: string;
  created_at: string;
  updated_at: string;
  active: boolean;
};

export type WebhookActivationResult = {
  project_id: string;
  webhook_enabled: boolean;
  webhook_path: string;
  secret: string;
  branch: string | null;
};

export type HealthResponse = {
  status: string;
  worker: WorkerStatus;
  cloudflare: CloudflareStatus;
  ai: AIStatus;
};

export type Project = {
  id: string;
  name: string;
  created_at: string;
  source_filename: string | null;
  analysis: Analysis | null;
  build_config: BuildConfig | null;
  builds: Build[];
  domains?: DomainRecord[];
  env_vars?: EnvVarRecord[];
  repository_url?: string | null;
  default_branch?: string | null;
  last_commit_sha?: string | null;
  webhook_enabled?: boolean;
};

export type WorkspaceView = "projects" | "builds" | "deployments" | "system";
export type WorkbenchTab = "overview" | "pipeline" | "deployments" | "domains" | "env";
