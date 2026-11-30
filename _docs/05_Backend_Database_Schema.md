DATA SPECIFICATION  |  ANATO3D
# Backend Database Schema
Relational model, table definitions, storage strategy, integrity rules and SQL starter schema.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Data model principles
Store structured metadata and workflow state in PostgreSQL; store large image arrays and mesh binaries in managed file/object storage.
Use opaque internal identifiers (UUIDs) for API resources. Do not expose raw DICOM UIDs as public IDs.
Store a one-way hash or pseudonymous representation of external UIDs for correlation where feasible; do not rely on hashes alone as anonymization.
Keep original input immutable and create new versioned derived artifacts for reconstructions, masks and meshes.
Track source lineage, model/pipeline versions, physical units and coordinate conventions.
## 2. Entity relationship overview
| Parent entity | Child entity | Relationship |
|---|---|---|
| cases | studies | One case has zero or more studies. |
| studies | series | One study has zero or more series. |
| series | dicom_instances | One series has zero or more source instances. |
| series | processing_jobs | One series can be processed by many jobs. |
| processing_jobs | segmentations | A job may create one or more segmentation artifacts. |
| segmentations | meshes | A segmentation may generate several mesh formats or revisions. |
| segmentations | measurements | Measurements belong to a segmentation revision. |
| processing_jobs | validation_runs | A job can have multiple validation runs. |
| cases | audit_events | Case actions are auditable. |

## 3. Table dictionary
| Table | Key fields | Purpose / rules |
|---|---|---|
| cases | case_id UUID PK, display_name, created_at, anonymization_status | Project/case root; avoid direct patient identity fields. |
| studies | study_id UUID PK, case_id FK, study_uid_hash, study_date, description | Study grouping; keep display metadata minimized. |
| series | series_id UUID PK, study_id FK, series_uid_hash, modality, rows, columns, slice_count, geometry_status, volume_path | One compatible imaging series and reconstructed volume pointer. |
| dicom_instances | instance_id UUID PK, series_id FK, sop_uid_hash, position_xyz, orientation, pixel_spacing, file_hash, file_path | Per-instance source-file and geometry inventory. |
| processing_jobs | job_id UUID PK, series_id FK, pipeline_version, model_version, status, progress, error_code, timestamps | Asynchronous reconstruction/segmentation/mesh job tracking. |
| segmentations | segmentation_id UUID PK, job_id FK, label_name, method, revision, mask_path, volume_mm3, surface_area_mm2 | Versioned mask and measurements. |
| meshes | mesh_id UUID PK, segmentation_id FK, format, file_path, vertex_count, face_count, watertight, mesh_volume_mm3 | 3D surface files and QA summary. |
| measurements | measurement_id UUID PK, segmentation_id FK, measurement_name, value, unit, method | Named and unit-aware measurements. |
| validation_runs | validation_id UUID PK, job_id FK, reference_id, dice_score, hd95_mm, volume_error_pct, report_path | Quantitative evaluation and report. |
| audit_events | event_id UUID PK, case_id FK, action, timestamp, details JSONB | Access/export/change trace for the prototype. |

## 4. PostgreSQL starter schema
This starter DDL illustrates core relationships. Review indexes, retention rules, authentication tables and organization-level tenancy before any shared or clinical deployment.
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE cases (
  case_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  display_name TEXT NOT NULL,
  anonymization_status TEXT NOT NULL DEFAULT 'unknown',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE studies (
  study_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  case_id UUID NOT NULL REFERENCES cases(case_id) ON DELETE CASCADE,
  study_uid_hash TEXT,
  study_date DATE,
  study_description TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE series (
  series_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  study_id UUID NOT NULL REFERENCES studies(study_id) ON DELETE CASCADE,
  series_uid_hash TEXT,
  modality TEXT NOT NULL,
  series_description TEXT,
  rows_count INTEGER,
  columns_count INTEGER,
  slice_count INTEGER,
  geometry_status TEXT NOT NULL DEFAULT 'pending',
  geometry_report JSONB NOT NULL DEFAULT '{}'::jsonb,
  volume_path TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE dicom_instances (
  instance_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  series_id UUID NOT NULL REFERENCES series(series_id) ON DELETE CASCADE,
  sop_uid_hash TEXT,
  file_hash TEXT NOT NULL,
  file_path TEXT NOT NULL,
  position_xyz DOUBLE PRECISION[],
  orientation DOUBLE PRECISION[],
  pixel_spacing DOUBLE PRECISION[],
  instance_status TEXT NOT NULL DEFAULT 'parsed',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (series_id, file_hash)
);

CREATE TABLE processing_jobs (
  job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  series_id UUID NOT NULL REFERENCES series(series_id) ON DELETE CASCADE,
  job_type TEXT NOT NULL,
  pipeline_version TEXT NOT NULL,
  model_version TEXT,
  status TEXT NOT NULL DEFAULT 'queued',
  progress SMALLINT NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
  config JSONB NOT NULL DEFAULT '{}'::jsonb,
  error_code TEXT,
  error_summary TEXT,
  started_at TIMESTAMPTZ,
  finished_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE segmentations (
  segmentation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES processing_jobs(job_id) ON DELETE CASCADE,
  label_name TEXT NOT NULL,
  method TEXT NOT NULL,
  revision INTEGER NOT NULL DEFAULT 1,
  mask_path TEXT NOT NULL,
  volume_mm3 DOUBLE PRECISION,
  surface_area_mm2 DOUBLE PRECISION,
  geometry_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (job_id, label_name, revision)
);

CREATE TABLE meshes (
  mesh_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  segmentation_id UUID NOT NULL REFERENCES segmentations(segmentation_id) ON DELETE CASCADE,
  format TEXT NOT NULL,
  file_path TEXT NOT NULL,
  vertex_count BIGINT,
  face_count BIGINT,
  watertight BOOLEAN,
  mesh_volume_mm3 DOUBLE PRECISION,
  qa_report JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE measurements (
  measurement_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  segmentation_id UUID NOT NULL REFERENCES segmentations(segmentation_id) ON DELETE CASCADE,
  measurement_name TEXT NOT NULL,
  value DOUBLE PRECISION NOT NULL,
  unit TEXT NOT NULL,
  method TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE validation_runs (
  validation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_id UUID NOT NULL REFERENCES processing_jobs(job_id) ON DELETE CASCADE,
  reference_id TEXT,
  dice_score DOUBLE PRECISION,
  iou_score DOUBLE PRECISION,
  hd95_mm DOUBLE PRECISION,
  average_surface_distance_mm DOUBLE PRECISION,
  volume_error_pct DOUBLE PRECISION,
  runtime_seconds DOUBLE PRECISION,
  report_path TEXT,
  metrics_json JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE audit_events (
  event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  case_id UUID REFERENCES cases(case_id) ON DELETE SET NULL,
  actor_id TEXT,
  action TEXT NOT NULL,
  timestamp TIMESTAMPTZ NOT NULL DEFAULT now(),
  details JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE INDEX idx_studies_case_id ON studies(case_id);
CREATE INDEX idx_series_study_id ON series(study_id);
CREATE INDEX idx_instances_series_id ON dicom_instances(series_id);
CREATE INDEX idx_jobs_series_status ON processing_jobs(series_id, status);
CREATE INDEX idx_segmentation_job_id ON segmentations(job_id);
CREATE INDEX idx_mesh_segmentation_id ON meshes(segmentation_id);
CREATE INDEX idx_validation_job_id ON validation_runs(job_id);
CREATE INDEX idx_audit_case_time ON audit_events(case_id, timestamp DESC);
## 5. Artifact directory convention
<storage-root>/
  cases/<case_uuid>/
    source/<import_uuid>/           # immutable source DICOM files
    volumes/<volume_uuid>/          # reconstructed volume and geometry sidecar
    segmentations/<segmentation_uuid>/
      mask.nrrd or mask.nii.gz
      metadata.json
    meshes/<mesh_uuid>/
      model.stl or model.obj
      metadata.json
    reports/<job_uuid>/
      geometry_qa.json
      validation_report.json
## 6. Data integrity and privacy
Use foreign keys and cascading behavior deliberately; deletion of a case must coordinate deletion of stored artifacts.
Never trust a client-provided path. Derive storage paths from internal UUIDs and validate every artifact reference.
Store array geometry explicitly: dimensions, origin, spacing, direction matrix, axis convention and units.
Keep a record of algorithm and model versions and a hash of configuration used to generate each artifact.
Protect audit logs and avoid full DICOM headers or patient identifiers in ordinary application logs.
Add backups, encryption, retention, user/role tables and access-control constraints before multi-user hosting.