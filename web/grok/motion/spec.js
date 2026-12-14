// Geometry is authored once, in the 100-unit Open Bot Avatar coordinate system.
window.ZivoraSpec = {
  family:[
    {version:1,id:'ray',name:'蝠鲼',body:{path:'M8 36 C8 25 19 33 29 26 C41 16 59 16 71 26 C81 33 92 25 92 36 C92 53 70 75 50 75 C30 75 8 53 8 36 Z'},eyes:{x:50,y:45,spacing:21,scale:1.24}},
    {version:1,id:'star',name:'海星',body:{path:'M50 9 C62 9 61 28 69 30 C77 32 91 28 91 40 C91 50 77 54 76 61 C75 68 84 83 74 87 C65 91 58 79 50 79 C42 79 35 91 26 87 C16 83 25 68 24 61 C23 54 9 50 9 40 C9 28 23 32 31 30 C39 28 38 9 50 9 Z'},eyes:{x:50,y:50,spacing:20,scale:1.17}},
    {version:1,id:'shell',name:'扇贝',body:{path:'M12 58 C5 48 8 38 17 35 C15 24 24 16 35 20 C42 10 58 10 65 20 C76 16 85 24 83 35 C92 38 95 48 88 58 C79 71 63 84 50 84 C37 84 21 71 12 58 Z'},eyes:{x:50,y:50,spacing:20,scale:1.17}},
    {version:1,id:'tako',name:'小章鱼',body:{path:'M16 47 C16 25 30 11 50 11 C70 11 84 25 84 47 C84 65 70 74 50 74 C30 74 16 65 16 47 Z'},eyes:{x:50,y:41,spacing:21,scale:1.18}},
    {version:1,id:'jelly',name:'水母',body:{path:'M9 52 C9 30 25 12 50 12 C75 12 91 30 91 52 C91 66 76 71 66 64 C58 72 42 72 34 64 C24 71 9 66 9 52 Z'},eyes:{x:50,y:41,spacing:21,scale:1.18}},
    {"version":1,"id":"dolphin","name":"海豚","body":{"path":"M9 72 C19 65 18 43 33 29 Q33 24 29 18 C25 10 41 11 51 20 C72 16 79 29 80 45 C94 45 98 55 84 60 C69 65 60 75 40 74 C31 73 24 81 13 82 Q5 82 9 72Z"},"eyes":{"x":56,"y":42,"spacing":17,"scale":1.05}},
    {"version":1,"id":"turtle","name":"海龟","body":{"path":"M24 36 C24 20 34 12 50 12 C66 12 76 20 76 36 C76 53 65 63 50 63 C35 63 24 53 24 36Z M19 65 C19 43 81 43 81 65 C81 91 19 91 19 65Z M27 51 L30 62 Q15 75 10 70 C6 63 12 46 27 51Z M73 51 Q88 46 90 63 C92 79 79 69 70 62Z"},"eyes":{"x":50,"y":42,"spacing":18,"scale":1.12}},
    {"version":1,"id":"puffer","name":"河豚","body":{"path":"M16 49 C16 29 31 16 52 16 C73 16 88 30 88 51 C88 70 72 85 52 85 C30 85 16 70 16 49Z M23 45 L23 57 Q8 69 8 56 V48 Q8 31 23 45Z"},"eyes":{"x":52,"y":49,"spacing":20,"scale":1.18}},
    {"version":1,"id":"seahorse","name":"海马","body":{"path":"M24 39 C24 19 36 11 49 11 C66 11 74 20 74 34 C74 52 47 56 47 70 C47 82 68 85 68 75 C68 69 62 69 59 73 C55 78 49 71 54 65 C63 55 82 62 80 76 C77 97 32 96 26 74 C23 64 29 57 24 53 C20 50 9 56 9 47 Q9 40 24 39Z"},"eyes":{"x":48,"y":35,"spacing":16,"scale":1}},
    {"version":1,"id":"seal","name":"海豹","body":{"path":"M18 47 C18 25 31 13 50 13 C69 13 82 25 82 47 C82 61 95 71 91 77 Q87 83 73 75 C65 88 35 88 27 75 Q13 83 9 77 C5 71 18 61 18 47Z"},"eyes":{"x":50,"y":41,"spacing":21,"scale":1.12}},
    {"version":1,"id":"crab","name":"螃蟹","body":{"path":"M19 56 C19 40 30 30 50 30 C70 30 81 40 81 56 C81 74 69 79 50 79 C31 79 19 74 19 56Z M23 51 C8 47 4 29 12 20 Q15 16 17 23 L21 30 L26 18 Q29 13 32 20 Q39 35 23 51Z M77 51 Q61 35 68 20 Q71 13 74 18 L79 30 L83 23 Q85 16 88 20 C96 29 92 47 77 51Z"},"eyes":{"x":50,"y":53,"spacing":18,"scale":1.09}},
    {"version":1,"id":"whale-shark","name":"鲸鲨","body":{"path":"M18 44 C30 41 32 21 56 21 C80 21 92 34 92 52 C92 71 77 81 55 81 C36 81 30 63 18 62 Q7 77 8 64 L8 36 Q8 25 18 44Z"},"eyes":{"x":59,"y":52,"spacing":22,"scale":1.13}},
    {"version":1,"id":"clownfish","name":"小丑鱼","body":{"path":"M20 42 Q34 25 48 25 C64 13 89 31 89 50 C89 69 66 87 47 75 Q30 73 20 58 C13 70 8 66 8 58 V42 C8 32 13 30 20 42Z"},"eyes":{"x":59,"y":49,"spacing":17,"scale":1.03}},
    {"version":1,"id":"squid","name":"鱿鱼","body":{"path":"M50 8 C61 8 86 38 87 50 C88 59 81 61 74 61 Q73 71 65 71 L35 71 Q27 71 26 61 C19 61 12 59 13 50 C14 38 39 8 50 8Z"},"eyes":{"x":50,"y":45,"spacing":19,"scale":1.12}},
    {"version":1,"id":"penguin","name":"企鹅","body":{"path":"M21 43 C21 23 33 11 50 11 C67 11 79 23 79 43 C80 51 95 62 90 70 Q87 75 77 68 C73 92 27 92 23 68 Q13 75 10 70 C5 62 20 51 21 43Z"},"eyes":{"x":50,"y":43,"spacing":18,"scale":1.08}}
  ],
  mini: {
    version:1,id:'mini',name:'小虎鲸',
    body:{path:'M12 58 C27 55 26 38 38 29 C39 24 36 21 34 18 C30 11 47 11 55 22 C76 19 92 34 92 53 C92 71 77 83 56 83 C36 83 28 73 12 65 Q7 62 12 58 Z'},
    eyes:{x:61,y:48,spacing:19,scale:1.12}
  },
  palette:{'dolphin':'#64aaff','turtle':'#59cf9c','puffer':'#ffcd49','seahorse':'#ff925d','seal':'#afc9e3','crab':'#ff6657','whale-shark':'#4676ad','clownfish':'#ff873f','squid':'#f695d7','penguin':'#37425e',mini:'#28437a',ray:'#50c6f2',star:'#ffb52f',shell:'#ff96bd',tako:'#ff8268',jelly:'#b29bff',eyes:'#172039',belly:'#fffaf0'},
  depth:7,
  labels:{sleep:'休息',idle:'待命',listening:'聆听',thinking:'思考',working:'工作',waiting:'等待',blocked:'受阻',done:'完成'},
  // Seconds since entry keep the recoil and the double hop in phase with the event.
  clips:{
    sleep(p) {p.eyes={arc:0,slit:1};p.sy=.8;p.lift=9;p.roll=14},
    idle(p,{wave},species) {
      const drift = wave(species === 'jelly' ? 2.8 : 4.2);
      p.lift -= drift * (species === 'jelly' ? 3 : 1.35);
      p.roll += 2*wave(5);
    },
    listening(p,{wave}) {p.roll=14+4*wave(2);p.lift=-4;p.sy=1.09;p.gazeY=-.35;p.yaw+=.18},
    thinking(p,{wave}) {
      p.roll = -14 + 5*wave(3);p.lift=-4*wave(3);p.gazeY=-.85;
      p.pitch += .12;
      p.gazeX = .8*Math.tanh(3*wave(4.6));
      p.squintL = .48;
      p.sy += .04;
    },
    working(p,{wave}) {
      const beat = wave(.62);
      p.sweep = 0;
      p.roll = 9 + 6*beat;p.yaw+=.18;p.pitch-=.16;
      p.lift = 5*beat;
      p.sy -= .06 + .045*beat;
      p.sx += .035 + .025*beat;
      p.gazeX = .75*Math.tanh(3*wave(1.24));
      p.gazeY = .54;
      p.squintL = p.squintR = .44;
    },
    waiting(p,{wave}) {
      const listen = Math.max(0,wave(3.4))**4;
      p.eyes = {arc:0,slit:0};
      p.roll = 13*wave(3.4);p.sy+=.08*listen;
      p.lift -= 7*listen;
      p.yaw += .25;
      p.gazeY = -.35;
    },
    blocked(p,{wave},species,age) {
      p.roll = -10 + 18*Math.exp(-3*age)*Math.sin(28*age);p.lift=8;p.yaw+=.35*wave(.6);
      p.sy = .76 + .02*wave(3);
      p.sx = 1.09;
      p.eyes = {arc:0,slit:1};
      p.gazeY = .7;
    },
    done(p,ctx,species,age) {
      const hop = Math.abs(Math.sin(6*age))*Math.exp(-.68*age);
      p.eyes = {arc:1,slit:0};
      p.lift -= 17*hop;
      p.roll -= 14*hop;
      p.sy += .09*hop;
      p.sx -= .06*hop;
    }
  }
};

// Open Bot Avatar Gallery and Studio colors, MIT © Dominik Scholz.
OpenBot.gallery.forEach((item,i)=>{
  const asset = {...item,name:['白兔','小猫','云朵','小幽灵','火箭'][i]};
  ZivoraSpec.family.push(asset);
  ZivoraSpec.palette[asset.id]=OpenBot.defaultColor(asset.id);
});
ZivoraSpec.all=[ZivoraSpec.mini,...ZivoraSpec.family];
ZivoraSpec.defaultLook = avatar_id => {
  const body_color=ZivoraSpec.palette[avatar_id];
  return {avatar_id,body_color,eye_color:OpenBot.toHex(OpenBot.autoEyeColor(OpenBot.parseHex(body_color))),auto_eyes:true};
};
