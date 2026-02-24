-- Schema DDL for the rebalancer database and vlan_state table.
-- This script is re-runnable (IF NOT EXISTS on all statements).
-- Execute as a MySQL user with CREATE privilege on rebalancer database.

CREATE DATABASE IF NOT EXISTS rebalancer
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS rebalancer.vlan_state (
    vlan_id               SMALLINT UNSIGNED    NOT NULL,
    vlan_name             VARCHAR(64)          NOT NULL,
    current_users         INT UNSIGNED         NOT NULL DEFAULT 0,
    max_users             INT UNSIGNED         NOT NULL,
    bandwidth_in_mbps     DECIMAL(10,2)        NOT NULL DEFAULT 0.00,
    bandwidth_out_mbps    DECIMAL(10,2)        NOT NULL DEFAULT 0.00,
    bandwidth_pct         DECIMAL(5,2)         NOT NULL DEFAULT 0.00,
    max_bandwidth_mbps    DECIMAL(10,2)        NOT NULL,
    warning_threshold_pct TINYINT UNSIGNED     NOT NULL DEFAULT 80,
    priority              TINYINT UNSIGNED     NOT NULL DEFAULT 1,
    is_active             TINYINT(1)           NOT NULL DEFAULT 1,
    last_updated          DATETIME             NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (vlan_id),
    INDEX idx_active_load (is_active, bandwidth_pct, current_users)
) ENGINE=InnoDB
  ROW_FORMAT=DYNAMIC
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

-- Grant all privileges on the rebalancer database to the FreeRADIUS user.
-- The radius user already owns the radius DB; this extends access to rebalancer.
GRANT ALL PRIVILEGES ON rebalancer.* TO 'radius'@'localhost';
FLUSH PRIVILEGES;
