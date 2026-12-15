// The same diagrams serve the process dialog and the workspace tab. Draw only
// the active one so opening the page never builds dozens of hidden SVG trees.
(function installFieldHelp() {
  const tip = $('setting-tip');
  if (!tip) return;
  const svg = tip.querySelector('svg');
  const accent = 'var(--accent)', base = 'var(--muted)', warm = 'var(--warm)';
  const topics = {
    skip: 'excluded_layers',
    paths: 'overhang_mode wave_pattern wave_instead_of_bridges adaptive_paths',
    order: 'print_order',
    pattern: 'next_layer_pattern wave_floor_use_hilbert wave_floor_hilbert_density_percent',
    spacing: 'arc_spacing_nozzle_ratio wave_line_spacing_mm wave_spacing_nozzle_ratio wave_corner_spacing_mm',
    rim: 'arc_anchor_rings',
    overlap: 'wall_overlap_mm wave_perimeter_overlap_mm',
    radius: 'arc_center_offset_mm max_radius_mm max_centers points_per_circle',
    corner: 'wave_corner_taper wave_corner_distance_mm wave_corner_angle_deg',
    flow: 'flow_multiplier wave_flow_mm3_per_mm initial_flow_percent',
    speed: 'arc_speed_mm_s minimum_arc_speed_mm_s wave_speed_mm_s wave_perimeter_speed_mm_s wave_floor_print_speed_mm_s wave_floor_perimeter_speed_mm_s far_speed_percent upper_speed_percent',
    fan: 'arc_part_percent arc_aux_percent arc_full_cooling wave_fan_override wave_fan_percent wave_aux_fan_override wave_aux_fan_percent wave_floor_fan_override wave_floor_fan_percent wave_floor_aux_fan_override wave_floor_aux_fan_percent support_fan_override support_fan_percent initial_fan_percent',
    channel: 'arc_aux_channel arc_klipper_aux_name',
    heat: 'wave_temperature_c',
    time: 'path_cooling_s minimum_arc_time_s wave_min_time_s wave_min_layer_time_s',
    layer: 'upper_slowdown_layers wave_floor_layers wave_floor_hilbert_layers wave_floor_speed_ramp',
    count: 'initial_path_count wave_max_iterations',
    gap: 'support_mode peel_gap_mm z_hop_mm',
    travel: 'travel_speed_mm_s wave_travel_speed_mm_s connected_travel_mm wipe_mm edge_coast_mm',
    retract: 'retract_length_mm retract_speed_mm_s wave_end_retract_mm',
    acceleration: 'support_acceleration_mm_s2',
    area: 'minimum_area_mm2 wave_min_new_area_mm2 minimum_coverage_percent',
    length: 'max_edge_gap_mm minimum_overhang_length_mm wave_min_length_mm wave_min_width_mm',
    height: 'z_min_mm z_max_mm'
  };
  const explain = {
    overhang_mode:'Arcs grow in concentric paths. Waves advance from the supported edge.',
    print_order:'Walls and infill print first to give the arcs an anchor. Overhang walls follow the arcs within each tool section. Slicer order uses the original bridge position.',
    next_layer_pattern:'Choose the path for eligible solid infill directly above the new support.',
    arc_part_percent:'Part fan output during Arcs and the next two layers. Editing this value enables Arc cooling.',
    arc_aux_percent:'Auxiliary fan output during Arcs and the next two layers. Set its printer channel in Fine tuning.',
    minimum_arc_speed_mm_s:'Lower speed limit when slowing a short arc to give it more cooling time.',
    arc_center_offset_mm:'Moves the arc center relative to the chosen starting point.',
    max_radius_mm:'Limits the radius of a generated arc.',
    max_centers:'Limits the number of candidate arc centers.',
    points_per_circle:'More points divide a circle into shorter straight segments.',
    flow_multiplier:'Scales the extrusion along each Arc path.',
    initial_flow_percent:'Sets flow for the first group of support paths.',
    initial_path_count:'Number of starting paths that use initial flow and cooling.',
    minimum_arc_time_s:'Short arcs slow down to approach this duration, within the speed limits.',
    support_mode:'Integrated support replaces bridge paths. Removable floors sit below the model where clearance permits.',
    upper_slowdown_layers:'Number of layers slowed within the support footprint.',
    upper_speed_percent:'Percentage of sliced speed inside the footprint above support.',
    far_speed_percent:'Scales print speed at the far end of the sequence of support paths.',
    adaptive_paths:'Favors supported starting points and paths connected to earlier branches.',
    path_cooling_s:'Reserves cooling time for each support path.',
    initial_fan_percent:'Fan output for the initial group of support paths.',
    support_fan_override:'Use a separate fan setting while printing generated support.',
    support_fan_percent:'Fan output while the support cooling override is active.',
    peel_gap_mm:'Vertical separation between the removable floor and the model.',
    edge_coast_mm:'Ends extrusion before the free end of the path.',
    wipe_mm:'Moves back along the deposited path before travel.',
    connected_travel_mm:'Short jumps between connected paths can skip retraction.',
    travel_speed_mm_s:'Nozzle speed when moving between paths without depositing filament.',
    support_acceleration_mm_s2:'Limits how quickly the nozzle changes speed on generated support.',
    retract_length_mm:'Length of filament pulled back before travel.',
    retract_speed_mm_s:'Speed at which the extruder pulls filament back.',
    max_edge_gap_mm:'Maximum allowed gap at the edge of a support path.',
    minimum_coverage_percent:'Minimum fraction of the eligible footprint that generated paths must cover.',
    z_min_mm:'Lower height limit for processing overhang regions.',
    z_max_mm:'Upper height limit for processing overhang regions.'
  };
  function draw(key, kind, field) {
    svg.replaceChildren();
    const raw = field.value, n = Number(raw) || 0;
    const bounded = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
    const on = field.type !== 'checkbox' || field.checked;
    function shape(tag, attrs) {
      const el = document.createElementNS(svg.namespaceURI,tag);
      for (const [name,val] of Object.entries(attrs)) el.setAttribute(name,val);
      svg.appendChild(el);
      return el;
    }
    function path(d, stroke=accent, width=3, dash='') {
      return shape('path',{d,stroke,fill:'none','stroke-width':width,'stroke-linecap':'round','stroke-linejoin':'round','stroke-dasharray':dash});
    }
    function circle(x,y,r,color) { shape('circle',{cx:x,cy:y,r,fill:color}); }
    function caption(x,y,copy) {
      shape('text',{x,y,fill:base,'font-size':10,'text-anchor':'middle'}).textContent=copy;
    }
    function arc(x,y,r) { path(`M${x} ${y} q0 ${-r} ${r} ${-r}`); }
    function bar(x,y,w,h,color) { shape('rect',{x,y,width:w,height:h,rx:2,fill:color}); }
    switch(kind) {
      case 'skip':
        for(let i=0;i<5;i++) bar(38,10+i*13,90,7,i===2?base:accent);
        caption(174,41,'Skipped layer'); break;
      case 'overlap': {
        const end=148-bounded(n*60,0,85);
        for(let x=38;x<=148;x+=22) path(`M${x} 12v53`,x===38?warm:base,5);
        for(let y=21;y<=58;y+=18) path(`M${end} ${y}H214`);
        caption(49,78,'Exposed wall'); caption(183,78,'Support'); break;
      }
      case 'rim': {
        const ellipse=(rx,ry,stroke,width)=>shape('ellipse',{cx:117,cy:35,rx,ry,stroke,fill:'none','stroke-width':width});
        ellipse(83,29,warm,2);
        ellipse(73,24,base,5);
        const visible=bounded(Math.floor(n),0,12);
        const pitch=Math.min(4,20/Math.max(1,visible));
        for(let i=0;i<visible;i++) ellipse(72-i*pitch,23-i*pitch,accent,Math.min(2,pitch*.7));
        path('M39 45 26 65h12',warm,1);
        caption(53,78,'Outer wall');
        caption(168,78,n===0?'Rings off':n>visible?`${n} rings (detail)`:`${n} anchor ring${n===1?'':'s'}`);
        break;
      }
      case 'spacing': {
        const step=bounded(7+n*(key.includes('ratio')?16:30),7,36);
        for(let r=15;r<128;r+=step) path(`M50 ${r+5}Q50 8 ${50+r} 8`); break;
      }
      case 'paths':
        if(key==='wave_instead_of_bridges'){
          bar(20,54,30,17,base);bar(185,54,30,17,base);
          if(on){for(let i=0;i<7;i++)path(`M${49+i*20} 54q15 -20 0 -35`);}
          else{for(let y=42;y<=53;y+=5)path(`M35 ${y}h165`,base);}
          break;
        }
        path('M39 65V15H63',base,6);
        for(let i=0;i<6;i++) {
          if(raw==='arc'||key==='adaptive_paths') arc(54+i*5,66,15+i*8);
          else path(`M${68+i*22} 14q20 25 0 50`);
        }
        if(raw==='zigzag') for(let i=0;i<5;i++) path(`M${68+i*22} ${i%2?14:64}h22`);
        if(key==='adaptive_paths' && on) circle(54,65,5,warm);
        break;
      case 'order': {
        const labels=raw==='slicer'?['Sliced paths','Bridge slot','Following paths']:['Walls + infill','Arcs / Waves','Overhang walls'];
        labels.forEach((v,i)=>{bar(9+i*77,27,64,8,i===1?accent:base);caption(41+i*77,58,v);});break;
      }
      case 'pattern':
        if(raw==='hilbert'||(key==='wave_floor_use_hilbert'&&on)||key.includes('density')){
          // A second-order Hilbert curve, traversed in deposition order.
          const vertices=[[0,0],[1,0],[1,1],[0,1],[0,2],[0,3],[1,3],[1,2],
                          [2,2],[2,3],[3,3],[3,2],[3,1],[2,1],[2,0],[3,0]];
          const pitch=key.includes('density')?bounded(24-n*.09,15,24):18;
          path(vertices.map(([x,y],i)=>(i?'L':'M')+(90+x*pitch)+' '+(5+y*pitch)).join(' '));
        }else for(let i=0;i<8;i++)path(`M${25+i*21} 59l31 -38`); break;
      case 'fan': {
        const aux=key.includes('aux'), percent=field.type==='checkbox'?(on?100:0):bounded(n,0,100);
        const x=aux?45:119;
        circle(x,25,14,base);circle(x,25,5,accent);
        for(let i=-1;i<=1;i++)path(aux?`M65 ${24+i*7}q40 0 ${50+percent*.67} ${18+i*5}`:`M${x+i*7} 43l${i*10} ${5+percent*.18}`,percent?accent:base,2,percent?'':'3 4');
        path('M78 70h113',base,5); break;
      }
      case 'channel':
        caption(45,40,'Printer');path('M73 35h53m-8 -7 8 7-8 7');caption(178,40,raw||'Auto channel');break;
      case 'radius':
        if(key==='max_centers'){for(let i=0;i<bounded(n,1,16);i++)circle(28+(i%8)*23,25+Math.floor(i/8)*25,4,accent);}
        else if(key==='points_per_circle'){const m=bounded(n,3,80);let d='';for(let i=0;i<m;i++){const a=i*2*Math.PI/m,x=120+60*Math.cos(a),y=40+31*Math.sin(a);d+=(i?'L':'M')+x+' '+y;circle(x,y,1.3,base);}path(d+'Z');}
        else {const x=key==='arc_center_offset_mm'?45+bounded(n*5,0,45):47;circle(x,62,4,warm);const r=key==='max_radius_mm'?bounded(n,12,65):46;arc(x,62,r);path(`M${x} 62l${r} ${-r}`,base,1,'4 4');}break;
      case 'corner': {
        const y=key.includes('angle')?bounded(n*.4,5,60):25;
        path(`M42 67L90 ${y}l117 44`,base);
        if(on) for(let i=1;i<=3;i++)path(`M${66-i*2} ${y+28+i*4}l25 -24l${key.includes('distance')?bounded(n*10,12,96):40} 15`);break;
      }
      case 'flow':
        path('M32 50q67 -53 174 -11',accent,bounded(n*(key.includes('percent')?.08:key.startsWith('wave')?40:8),1,20));break;
      case 'speed': case 'acceleration':
        path('M24 63h194',base,2);path(kind==='acceleration'?`M30 59l${bounded(140/(1+n/500),8,140)} -40h44`:`M28 43h${bounded(15+n*2,15,175)}l-7 -6`);
        caption(119,77,kind==='acceleration'?'Time →':'Along the printed path');break;
      case 'heat':
        path('M88 13h63v20l-23 23h-17L88 33Z',base);for(let i=0;i<bounded(Math.ceil(n/70),0,5);i++)path(`M${92+i*12} 73q8 -5 0 -12`,warm,2);break;
      case 'time':
        shape('circle',{cx:83,cy:39,r:26,stroke:base,fill:'none','stroke-width':3});path('M83 19v20l14 7');caption(164,43,n+' s');break;
      case 'layer': case 'height':
        for(let i=0;i<7;i++){const active=kind==='layer'?i<bounded(n,0,7):key==='z_min_mm'?i>=3:i<=3;bar(45,63-i*8,150,4,active?accent:base);}
        if(kind==='height')path('M29 40h181',warm,1,'3 4');break;
      case 'count':
        for(let i=0;i<9;i++)path(`M${38+i*18} 62v-41`,i<n?accent:base);break;
      case 'gap': {
        const lift=key==='support_mode'?(raw==='removable'?19:0):bounded(n*34,0,38);
        if(key==='z_hop_mm'){path('M27 60h186',base,6);path(`M45 55v-${lift}h148v${lift}`,accent,3,'5 4');}
        else{path('M44 21h152',base,7);path(`M44 ${29+lift}h152`,accent,5);}break;
      }
      case 'travel':
        path('M25 57h60m67 -29h58',base,6);
        if(key==='wipe_mm'||key==='edge_coast_mm')path(`M85 57h-${bounded(n*15,1,59)}`,warm,3);
        else path('M85 57l67 -29',accent,2,'5 4');break;
      case 'retract':
        path('M91 34h54v18l-19 18h-16L91 52Z',base);path(`M118 49V${40-bounded(n*4,4,31)}l-6 7`);break;
      case 'area': {
        const w=key.includes('percent')?bounded(n,0,100):bounded(Math.sqrt(n)*6,6,101);
        shape('rect',{x:58,y:12,width:110,height:53,fill:'none',stroke:base,'stroke-dasharray':'4 3'});
        bar(61,15,w,47,accent);break;
      }
      case 'length':
        path('M42 19v42m0 -21h148m0 -21v42',base,2);path(`M43 40h${bounded(n*8,2,147)}`,accent,5);break;
    }
  }
  let active=null, pinned=false, closeTimer;
  function cancelClose(){ clearTimeout(closeTimer); }
  function delayClose(){ cancelClose(); closeTimer=setTimeout(()=>{if(!pinned)hide();},160); }
  tip.addEventListener('pointerenter',cancelClose);
  tip.addEventListener('pointerleave',delayClose);
  function hide() { cancelClose(); if(active) active.button.removeAttribute('aria-describedby'); tip.hidden=true; active=null; pinned=false; }
  function position() {
    if(!active)return;
    const r=active.button.getBoundingClientRect(), box=tip.getBoundingClientRect();
    if(r.bottom<0 || r.top>innerHeight || !r.width){hide();return;}
    tip.style.left=Math.max(8,Math.min(innerWidth-box.width-8,r.left))+'px';
    tip.style.top=Math.max(8,Math.min(innerHeight-box.height-8,r.bottom+box.height+10<=innerHeight?r.bottom+7:r.top-box.height-7))+'px';
  }
  function show(item) {
    cancelClose();
    if(active && active!==item)hide();
    active=item;
    const {field,key,kind,label,button}=item;
    tip.querySelector('strong').textContent=label.textContent;
    const unit=field.closest('.field').querySelector('.number-control span')?.textContent || '';
    tip.querySelector('output').textContent=field.type==='checkbox'?(field.checked?'On':'Off'):field.selectedOptions?.[0]?.textContent || [field.value,unit].filter(Boolean).join(' ');
    tip.querySelector('p').textContent=explain[key] || field.closest('.field').querySelector('.field-help')?.textContent || label.textContent;
    draw(key,kind,field);
    tip.hidden=false;button.setAttribute('aria-describedby',tip.id);position();
  }
  for(const [kind,keys] of Object.entries(topics)) for(const key of keys.split(' ')) {
    const field=$(key), label=field?.labels?.[0];
    if(!label)continue;
    const wrap=document.createElement('span'), button=document.createElement('button');
    wrap.className='field-name';button.type='button';button.className='field-info';button.textContent='?';
    button.setAttribute('aria-label','Explain '+label.textContent);
    label.before(wrap);wrap.append(label,button);
    const item={key,kind,field,label,button};
    wrap.addEventListener('pointerenter',e=>{if(e.pointerType!=='touch'&&!pinned)show(item);});
    wrap.addEventListener('pointerleave',()=>{if(active===item&&!pinned&&document.activeElement!==button)delayClose();});
    button.addEventListener('focus',()=>show(item));
    button.addEventListener('blur',hide);
    button.addEventListener('click',()=>{if(active===item&&pinned)hide();else{show(item);pinned=true;}});
    field.addEventListener('input',()=>{if(active===item)show(item);});
  }
  document.addEventListener('keydown',e=>{if(e.key==='Escape')hide();});
  document.addEventListener('pointerdown',e=>{if(active&&!active.button.parentElement.contains(e.target)&&!tip.contains(e.target))hide();});
  window.addEventListener('resize',position);
  window.addEventListener('scroll',position,true);
})();
