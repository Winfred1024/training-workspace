CREATE TABLE organizations(id text primary key, name text not null);
CREATE TABLE projects(id text primary key, organization_id text not null references organizations, name text not null, resources jsonb not null default '[]');
CREATE TABLE users(
 id text primary key, project_id text not null references projects, login text not null, name text not null,
 department text not null default '', position text not null default '', roles text[] not null, password text,
 activation text, expires timestamptz, failures int default 0, locked_until timestamptz, unique(project_id,login),
 unique(project_id,id));
CREATE TABLE logins(token text primary key,user_id text not null references users, expires timestamptz not null);
CREATE TABLE courses(project_id text references projects,id int,title text not null,lesson_date date not null,
 deadline timestamptz not null,published boolean not null default false, version int not null default 1,resources jsonb not null default '[]',replay text not null default '',primary key(project_id,id));
CREATE TABLE forms(project_id text,course_id int,version int,schema jsonb not null,uploads jsonb not null,primary key(project_id,course_id,version),foreign key(project_id,course_id) references courses);
CREATE TABLE enrollments(project_id text,course_id int,user_id text,enabled boolean not null default true,assistant_id text,extension timestamptz,reason text not null default '',
 primary key(project_id,course_id,user_id),foreign key(project_id,course_id) references courses,
 foreign key(project_id,user_id) references users(project_id,id), foreign key(project_id,assistant_id) references users(project_id,id));
CREATE TABLE files(id text primary key,project_id text not null,course_id int not null,user_id text not null,mock boolean not null,
 field text not null,name text not null,size bigint not null,sha256 text not null,status text not null default 'partial',
 received int[] not null default '{}', updated_at timestamptz default now(),metadata jsonb not null default '{}',
 foreign key(project_id,user_id) references users(project_id,id));
CREATE INDEX file_lookup ON files(project_id,user_id,course_id,field,mock,sha256);
CREATE TABLE drafts(project_id text,course_id int,user_id text,mock boolean,answers jsonb not null,file_ids text[] not null,schema_version int not null,updated_at timestamptz default now(),
 primary key(project_id,course_id,user_id,mock),foreign key(project_id,course_id,user_id) references enrollments);
CREATE TABLE submissions(id text primary key,project_id text not null,course_id int not null,user_id text not null,mock boolean not null,version int not null,schema_version int not null,answers jsonb not null, submitted_at timestamptz not null,receipt text not null unique,request_id text not null,
 status text not null default '待核验' check(status in ('待核验','待补交','有效','无效')),reason text not null default '',
 foreign key(project_id,course_id,user_id) references enrollments,foreign key(project_id,course_id,schema_version) references forms,
 unique(project_id,course_id,user_id,mock,version),unique(project_id,course_id,user_id,mock,request_id));
CREATE TABLE attachments(submission_id text references submissions,file_id text references files,primary key(submission_id,file_id));
CREATE TABLE evaluations(id bigint generated always as identity primary key,submission_id text references submissions not null,score numeric check(score between 0 and 100),conclusion text not null,evidence text not null,advice text not null,published boolean not null default false,author text references users,source text not null,created_at timestamptz default now());
CREATE INDEX eval_idx ON evaluations(submission_id,id desc);
CREATE TABLE analytics(id bigint generated always as identity primary key,project_id text references projects,source text not null,user_id text, data jsonb not null, created_at timestamptz default now(), foreign key(project_id,user_id) references users(project_id,id));
CREATE TABLE jobs(id text primary key,project_id text references projects,kind text not null,file_id text references files on delete cascade,status text default 'queued',attempts int default 0,error text,created_at timestamptz default now(),next_at timestamptz default now(),finished_at timestamptz);
CREATE TABLE agent_imports(id text primary key references files,agent text not null,parser_version text not null,status text not null);
CREATE TABLE agent_sessions(id text primary key,import_id text references agent_imports,external_id text,title text,model text,started_at text,ended_at text);
CREATE TABLE agent_messages(id bigint generated always as identity primary key,session_id text references agent_sessions,seq int,role text,content text,recorded_at text,unique(session_id,seq));
CREATE TABLE agent_tool_calls(id bigint generated always as identity primary key,message_id bigint references agent_messages,name text,arguments jsonb,result jsonb);
CREATE TABLE agent_artifacts(session_id text references agent_sessions,data jsonb);
CREATE TABLE agent_metrics(session_id text primary key references agent_sessions,data jsonb);
CREATE TABLE audit(id bigint generated always as identity primary key,project_id text references projects,actor text,action text,target text,created_at timestamptz default now());
CREATE VIEW latest_work AS SELECT DISTINCT ON (project_id,course_id,user_id) * FROM submissions WHERE NOT mock ORDER BY project_id,course_id,user_id,version DESC;
