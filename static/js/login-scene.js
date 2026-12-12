// 登入頁背景的 3D 場景：疊出老虎＋鴨子的厚度、把環繞文字一個字一個字排成一圈
// 圖片在 static/img/：mascot.png（正面）、mascot-edge.png（側邊厚度）、mascot-backing.png（墊底剪影）
(function () {
  const mascot = document.getElementById('login-mascot');
  const ring = document.getElementById('login-ring');
  if (!mascot || !ring) return;

  function layer(src, z, flip) {
    const img = document.createElement('img');
    img.src = src;
    img.alt = '';
    img.style.transform = `translateZ(${z}px)` + (flip ? ' rotateY(180deg)' : '');
    return img;
  }

  // 最底下墊一層跟背景同色的實心剪影，後面的大字 NTUST 才不會從老虎紋路的縫隙透出來
  const backing = layer('img/mascot-backing.png', -3);
  backing.style.backfaceVisibility = 'visible';
  mascot.append(backing);
  // 疊 5 層：最前和最後一層是正面圖，中間三層用更深的灰當側邊厚度
  for (let z = -2; z <= 2; z++) {
    const face = Math.abs(z) === 2;
    const img = layer(face ? 'img/mascot.png' : 'img/mascot-edge.png', z, z === -2);
    if (!face) img.style.backfaceVisibility = 'visible';
    mascot.append(img);
  }

  // 環繞文字：每個字元平均排在半徑 220px 的圓上
  const chars = [...'NTUST · NATIONAL TAIWAN UNIVERSITY OF SCIENCE AND TECHNOLOGY · '];
  chars.forEach((ch, i) => {
    const s = document.createElement('span');
    s.textContent = ch;
    s.style.transform = `rotateY(${i * 360 / chars.length}deg) translateZ(220px)`;
    ring.append(s);
  });
})();
