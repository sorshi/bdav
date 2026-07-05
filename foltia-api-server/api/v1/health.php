<?php
/*
 * GET /api/v1/health.php
 *
 * 簡易ヘルスチェック。bdav 側の --foltia-url 接続確認用。
 * Basic Auth 設定時は他の API と同じ認証を要求する。
 */

include_once dirname(__FILE__) . "/_common.php";

$db_ok = false;
$db_error = null;
try {
    $con = api_open_db_and_auth();
    $stmt = $con->query("SELECT 1");
    $db_ok = (bool)$stmt;
} catch (Exception $e) {
    $db_error = true;
}

api_send_json(array(
    "status"    => $db_ok ? "ok" : "degraded",
    "service"   => "foltia",
    "api"       => "v1",
    "db"        => $db_ok ? "ok" : "error",
    "db_error"  => $db_error ? "internal error" : null,
));
