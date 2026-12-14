export function siteAngle(input:string, latitude:boolean) {
  const text=input.trim().toUpperCase();
  const match=text.match(/^([+-]?\d+(?:\.\d+)?)(?:[\s°:]+(\d+(?:\.\d+)?)(?:[\s'′:]+(\d+(?:\.\d+)?))?\s*['′"″]?)?\s*°?\s*([NSEW])?$/);
  const limit=latitude?90:180;
  if(!match)throw new Error('Enter coordinates as decimal degrees or degrees, minutes and seconds.');
  const [,degrees,minutes,seconds,hemisphere]=match;
  if(hemisphere&&!(latitude?'NS':'EW').includes(hemisphere))throw new Error('Use N/S for latitude and E/W for longitude.');
  const negative=degrees.startsWith('-');
  if((negative&&hemisphere&&'NE'.includes(hemisphere))||(degrees.startsWith('+')&&hemisphere&&'SW'.includes(hemisphere)))
    throw new Error('The sign and hemisphere must agree.');
  if(+(minutes||0)>=60||+(seconds||0)>=60||(minutes&&degrees.includes('.'))||(seconds&&minutes.includes('.')))
    throw new Error('Minutes and seconds must be below 60. Put decimals in the final component.');
  const absolute=Math.abs(+degrees)+ +(minutes||0)/60+ +(seconds||0)/3600;
  if(absolute>limit)throw new Error(`${latitude?'Latitude':'Longitude'} must be within ±${limit}°.`);
  return absolute*(negative|| (hemisphere&&'SW'.includes(hemisphere))?-1:1);
}


export function equatorialAngle(input:string, rightAscension:boolean) {
  const text=input.trim();
  if(!rightAscension)return siteAngle(text,true);
  if(/^\+?(?:\d+(?:\.\d+)?|\.\d+)\s*°?$/.test(text)){
    const degrees=Number(text.replace('°',''));
    if(degrees>=0&&degrees<360)return degrees;
  }
  const hms=text.match(/^(\d{1,2})[hH :]+(\d{1,2})[mM :]+(\d{1,2}(?:\.\d+)?)[sS]?$/);
  if(hms&&+hms[1]<24&&+hms[2]<60&&+hms[3]<60)return 15*(+hms[1]+ +hms[2]/60+ +hms[3]/3600);
  if(text.includes('°')){
    const parts=text.match(/^(\d{1,3})°\s*(\d{1,2})['′]\s*(\d{1,2}(?:\.\d+)?)["″]?$/);
    if(parts&&+parts[1]<360&&+parts[2]<60&&+parts[3]<60)return +parts[1]+ +parts[2]/60+ +parts[3]/3600;
  }
  throw new Error('Enter RA as decimal degrees, hours:minutes:seconds, or degrees° minutes′ seconds″.');
}
