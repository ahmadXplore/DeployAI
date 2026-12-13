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
  message: string;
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
};

export type WorkspaceView = "projects" | "builds" | "deployments" | "system";
export type WorkbenchTab = "overview" | "pipeline" | "deployments";
