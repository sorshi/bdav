<?php
/*
 * GET /api/v1/recordings.php?filename={basename}
 *
 * ファイル名 (basename) から foltia_subtitle を逆引きして、
 * 録画メタデータ + 局情報 + CM カット情報 + チャプター点をまとめて返す。
 *
 * 想定クライアント: bdav (Linux BDAV authoring CLI)
 */

include_once dirname(__FILE__) . "//_common.php";

$con = api_open_db_and_auth();

$filename = api_normalize_basename(
    isset($_GET['filename']) ? $_GET['filename'] : null
);
if ($filename === null || $filename === '') {
    api_send_error(400, "missing query parameter: filename");
    exit;
}

// 録画メタデータ + 局情報 JOIN
$sql = "
SELECT
    fs.pid, fs.tid, fs.stationid, fs.countno, fs.subtitle,
    fs.startdatetime, fs.enddatetime, fs.lengthmin,
    fs.m2pfilename, fs.syobocalrev, fs.aspect,
    fst.stationname, fst.digitalch, fst.digitalstationband,
    fst.stationcallsign, fst.cmeditdetectthreshold, fst.receiving
FROM foltia_subtitle fs
LEFT JOIN foltia_station fst ON fst.stationid = fs.stationid
WHERE fs.m2pfilename = :filename
LIMIT 1
";
try {
    $stmt = $con->prepare($sql);
    $stmt->execute(array(':filename' => $filename));
    $row = $stmt->fetch(PDO::FETCH_ASSOC);
} catch (PDOException $e) {
    api_send_error(500, "db error");
    exit;
}

if (!$row) {
    api_send_error(404, "recording not found", array("filename" => $filename));
    exit;
}

$pid = (int)$row['pid'];

// CM 情報
$cmsql = "
SELECT
    EXTRACT(EPOCH FROM starttime) AS start_sec,
    EXTRACT(EPOCH FROM stoptime)  AS stop_sec,
    sectiontype
FROM foltia_cminfo
WHERE pid = :pid
ORDER BY starttime
";
try {
    $stmt = $con->prepare($cmsql);
    $stmt->execute(array(':pid' => $pid));
    $cmrows = $stmt->fetchAll(PDO::FETCH_ASSOC);
} catch (PDOException $e) {
    api_send_error(500, "db error");
    exit;
}

$cminfo = array();
foreach ($cmrows as $r) {
    $cminfo[] = array(
        "start_sec"   => (float)$r['start_sec'],
        "stop_sec"    => (float)$r['stop_sec'],
        "sectiontype" => (int)$r['sectiontype'],
    );
}

$response = array(
    "pid"           => $pid,
    "filename"      => $row['m2pfilename'],
    "tid"           => (int)$row['tid'],
    "countno"       => (int)$row['countno'],
    "subtitle"      => $row['subtitle'],
    "startdatetime" => api_bigint_to_iso8601($row['startdatetime']),
    "enddatetime"   => api_bigint_to_iso8601($row['enddatetime']),
    "lengthmin"     => (int)$row['lengthmin'],
    "syobocal_rev"  => isset($row['syobocalrev']) ? (int)$row['syobocalrev'] : null,
    "station" => array(
        "stationid"   => (int)$row['stationid'],
        "name"        => $row['stationname'],
        "remote_no"   => $row['digitalch'] !== null ? (int)$row['digitalch'] : null,
        "band"        => $row['digitalstationband'] !== null ? (int)$row['digitalstationband'] : null,
        "band_name"   => api_band_name($row['digitalstationband']),
        "network_id"  => api_band_to_onid($row['digitalstationband']),
        "callsign"    => $row['stationcallsign'],
        "cm_expected" => isset($row['cmeditdetectthreshold']) ? ((int)$row['cmeditdetectthreshold'] >= 1) : null,
    ),
    "cminfo"       => $cminfo,
    "chapters_sec" => api_derive_chapters_sec($cminfo),
);

api_send_json($response);
