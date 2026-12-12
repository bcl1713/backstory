import mermaid from 'mermaid';
import { installFrameProtocol } from './mermaid-frame-protocol.js';
import { safeSvg, svgViewport } from './mermaid-svg.js';
import { DIAGRAM_LIMITS } from './mermaid-model.js';
// The opaque document has no access to the parent's theme or preferences.
// Keep its own light paper and ink together without extending the protocol.
for (const token of ['bg-surface', 'bg-elevated', 'text-primary', 'text-muted']) {
  document.body.style.setProperty('--' + token, BACKSTORY_DIAGRAM_THEME[token]);
}
document.body.style.backgroundColor = 'var(--bg-surface)';
const config={startOnLoad:false,securityLevel:'strict',htmlLabels:false,theme:'default',fontFamily:'system-ui, sans-serif',fontSize:16,logLevel:'fatal',suppressErrorRendering:true,maxTextSize:DIAGRAM_LIMITS.source,maxEdges:DIAGRAM_LIMITS.edges,arrowMarkerAbsolute:false,layout:'dagre',flowchart:{htmlLabels:false,useMaxWidth:true,defaultRenderer:'dagre-wrapper',curve:'linear'}, deterministicIds:true, deterministicIDSeed:'bounded-flowchart'};
config.secure=Object.keys(config);
mermaid.initialize(config);
installFrameProtocol(window, document.body.dataset.parentOrigin, async (canonical,stage)=>{
  const main=document.getElementById('diagram'), staging=document.createElement('div');
  staging.style.visibility='hidden';staging.style.position='absolute';staging.style.width='100%';
  main.append(staging);
  try {
    const result=await mermaid.render('diagram-svg',canonical,staging);
    // No bindFunctions, DOM import, or SVG transfer across the frame boundary.
    stage('sanitize');
    const svg=safeSvg(result.svg,document,stage);
    stage('mount-size');
    main.replaceChildren(svg);
    document.body.style.margin='0';main.style.overflow='auto';main.style.maxHeight=`${DIAGRAM_LIMITS.height}px`;
    // Reply with a bounded natural viewport so parent CSS can respond to later
    // resize without a second message, frame reload, or source resend.
    return svgViewport(svg);
  } finally { staging.remove(); }
});
