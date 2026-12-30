import { inspectCard } from '@/test/metric-cards'

console.log(JSON.stringify([await inspectCard('#123456'), await inspectCard('#F2F4F7')]))
