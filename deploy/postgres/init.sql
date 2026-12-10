-- Local development only. Two roles: the owner runs migrations; the runtime role is subject to RLS.
CREATE ROLE ap_owner LOGIN PASSWORD 'ap_owner_dev';
CREATE ROLE ap_app LOGIN PASSWORD 'ap_app_dev' NOSUPERUSER NOBYPASSRLS;
CREATE DATABASE ap_agent OWNER ap_owner;
