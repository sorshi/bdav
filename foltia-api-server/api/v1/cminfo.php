<?php
/*
 * GET /api/v1/cminfo.php?pid={pid}
 *
 * 指定 PID の foltia_cminfo + 派生チャプター点だけを返す軽量版。
 * PID 既知のクライアントや他用途向け。
 */

include_once dirname(__FILE__) . "/_common.php";

$con = api_open_db_and_auth();

$pid_raw = isset($_GET['pid']) ? $_GET['pid'] : null;
if ($pid_raw === null || $pid_raw === '') {
    api_send_error(400, "missing query parameter: pid");
    exit;
}
if (!preg_match('/^[0-9]+$/', (string)$pid_raw)) {
    api_send_error(400, "pid must be a non-negative integer");
    exit;
}
$pid = (int)$pid_raw;

$sql = "
SELECT
    EXTRACT(EPOCH FROM starttime) AS start_sec,
    EXTRACT(EPOCH FROM stoptime)  AS stop_sec,
    sectiontype
FROM foltia_cminfo
WHERE pid = :pid
ORDER BY starttime
";
try {
    $stmt = $con->prepare($sql);
    $stmt->execute(array(':pid' => $pid));
    $rows = $stmt->fetchAll(PDO::FETCH_ASSOC);
} catch (PDOException $e) {
    api_send_error(500, "db error");
    exit;
}

$cminfo = array();
foreach ($rows as $r) {
    $cminfo[] = array(
        "start_sec"   => (float)$r['start_sec'],
        "stop_sec"    => (float)$r['stop_sec'],
        "sectiontype" => (int)$r['sectiontype'],
    );
}

api_send_json(array(
    "pid"          => $pid,
    "cminfo"       => $cminfo,
    "chapters_sec" => api_derive_chapters_sec($cminfo),
));
